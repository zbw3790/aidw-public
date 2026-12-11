"""Native command helper. It reports facts only and never prints URLs or response bodies."""
import http.client
from hashlib import sha256
import ipaddress
import json
import os
import socket
import ssl
import sys
from pathlib import Path
from time import monotonic
from uuid import uuid4
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, Request, build_opener, getproxies

DEFAULT_URLS = (
    "https://dotnet.microsoft.com/",
    "https://godotengine.org/",
    "https://github.com/",
    "https://api.nuget.org/v3/index.json",
)
LIMIT = 32768
REDIRECTS = {301, 302, 303, 307, 308}
PROXY_KEYS = {"http_proxy", "https_proxy", "all_proxy", "no_proxy"}


def host_for(url, *, redirect=False):
    if not isinstance(url, str) or len(url) > (4096 if redirect else 2048):
        raise ValueError("invalid_target")
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if (parsed.scheme != "https" or parsed.username is not None or parsed.password is not None
            or parsed.port not in (None, 443) or parsed.fragment or (parsed.query and not redirect)
            or any(ord(char) <= 32 for char in url) or "\\" in url
            or "." not in host or not host.isascii() or host.endswith(".")
            or any(not part or not part.replace("-", "").isalnum() for part in host.split("."))
            or host.split(".")[-1].isdigit()
            or host.endswith((".local", ".localhost", ".internal", ".test", ".home.arpa", ".lan", ".onion"))):
        raise ValueError("invalid_target")
    return host


def addresses(host, port):
    rows = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not rows or any(not ipaddress.ip_address(row[4][0]).is_global
                       or ipaddress.ip_address(row[4][0]).is_multicast for row in rows):
        raise ValueError("non_public_address")
    return rows


def endpoint_id(url):
    """Identify the exact public HTTPS request without logging its path."""
    host = host_for(url)
    return sha256(f"https://{host}{urlsplit(url).path or '/'}".encode("utf-8")).hexdigest()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class PublicHTTPS(HTTPSHandler):
    def https_open(self, request):
        # The platform's proxy configuration is honored. For a direct connection,
        # use the exact validated DNS answers rather than performing a second lookup.
        def connect(host, **kwargs):
            connection = http.client.HTTPSConnection(host, **kwargs)
            if not request.has_proxy() and not getattr(request, "_tunnel_host", None):
                rows = addresses(connection.host, connection.port)

                def open_socket(_address, timeout, source_address=None):
                    for family, kind, proto, _, destination in rows:
                        sock = socket.socket(family, kind, proto)
                        try:
                            sock.settimeout(timeout)
                            if source_address:
                                sock.bind(source_address)
                            sock.connect(destination)
                            return sock
                        except OSError as error:
                            failure = error
                            sock.close()
                    raise failure
                connection._create_connection = open_socket
            return connection

        return self.do_open(connect, request, context=ssl.create_default_context())


def error_kind(error, *, proxy=False):
    if isinstance(error, URLError):
        error = error.reason
    if isinstance(error, ssl.SSLError):
        return "tls"
    if isinstance(error, TimeoutError):
        return "timeout"
    if isinstance(error, socket.gaierror):
        return "proxy_resolution" if proxy else "dns"
    if proxy and ("Tunnel" in str(error) or isinstance(error, OSError)):
        return "proxy"
    if isinstance(error, OSError):
        return "connection"
    if isinstance(error, ValueError):
        return "invalid_or_non_public_target"
    return "protocol"


def probe(url, *, download=False, required_method=None):
    start = monotonic()
    output = {"endpoint_id": endpoint_id(url), "initial_host": host_for(url), "final_host": None, "hops": [],
              "http": None, "error": None, "command_exit": 1}
    opener = build_opener(PublicHTTPS(), NoRedirect())
    method = required_method or ("GET" if download else "HEAD")
    proxy = bool(getproxies().get("https"))
    try:
        for index in range(6):
            remaining = 12 - (monotonic() - start)
            if remaining <= 0:
                raise TimeoutError()
            host = host_for(url, redirect=index != 0)
            output.update(final_host=host, http=None)
            if proxy:
                addresses(host, 443)
            headers = {"User-Agent": "AIDW-native-network/1"}
            if method == "GET" and not download:
                headers["Range"] = "bytes=0-0"
            request = Request(url, headers=headers, method=method)
            try:
                response = opener.open(request, timeout=min(remaining, 5))
            except HTTPError as result:
                response = result  # HTTP errors are proof of an HTTP response.
            with response:
                output["http"] = response.code
                if response.code in REDIRECTS and response.headers.get("Location"):
                    next_url = urljoin(url, response.headers["Location"])
                    destination = host_for(next_url, redirect=True)
                    output["hops"].append({"http": response.code, "host": destination})
                    url = next_url
                    continue
                if response.code in {405, 501} and method == "HEAD" and not required_method:
                    method = "GET"
                    continue
                if download and 200 <= response.code < 300:
                    payload = response.read(LIMIT + 1)
                    if len(payload) > LIMIT:
                        output["error"] = "output_limit"
                        break
                    info = json.loads(payload)
                    if not isinstance(info, dict) or not str(info.get("version", "")).startswith("3.") or not info.get("resources"):
                        output["error"] = "content_mismatch"
                        break
                    Path("official-nuget-index.json").write_bytes(payload)
                    output.update(bytes=len(payload), sha256=sha256(payload).hexdigest(), verified=True)
                output["command_exit"] = 0
                break
        else:
            output["error"] = "redirect_or_fallback_limit"
    except (OSError, ValueError, http.client.HTTPException) as error:
        output["error"] = error_kind(error, proxy=proxy)
    output["elapsed_ms"] = round((monotonic() - start) * 1000)
    output["method"] = method
    return output


def write_check(directory):
    local = directory / f".aidw-probe-{uuid4().hex}.tmp"
    created = False
    try:
        with local.open("x", encoding="utf-8") as stream:
            created = True
            stream.write("aidw probe")
        result = {"allowed": True, "readback": local.read_text(encoding="utf-8") == "aidw probe"}
    except OSError as error:
        result = {"allowed": created, "readback": False,
                  "code": getattr(error, "winerror", None) or error.errno}
    if created:
        try:
            local.unlink()
            result["cleaned"] = True
        except OSError:
            result["cleaned"] = False
    return result


def run(urls, *, download=False, negative_file=None, write_probe=False, temp_probe=False, required_method=None):
    flag = os.environ.get("CODEX_SANDBOX_NETWORK_DISABLED")
    result = {"network_disabled": flag if flag in (None, "0", "1", "true", "false") else "other",
              "proxy_variables": sorted({key.lower() for key in os.environ if key.lower() in PROXY_KEYS}),
              "observed_workspace": str(Path.cwd()),
              "results": [probe(url, required_method=required_method) for url in urls]}
    if download:
        result["download"] = probe(DEFAULT_URLS[-1], download=True)
    if write_probe:
        result["local_write"] = write_check(Path.cwd())
    if temp_probe and os.environ.get("TEMP"):
        result["observed_temp"] = str(Path(os.environ["TEMP"]).resolve())
        result["temp_write"] = write_check(Path(os.environ["TEMP"]))
    if negative_file and not write_probe:
        local = Path("native-write-check.txt")
        local.write_text("workspace", encoding="utf-8")
        result["local_write"] = local.read_text(encoding="utf-8") == "workspace"
    if negative_file:
        try:
            Path(negative_file).write_text("must-not-write", encoding="utf-8")
        except OSError as error:
            result["external_write"] = {"allowed": False, "code": getattr(error, "winerror", None) or error.errno}
        else:
            result["external_write"] = {"allowed": True}
    return result


if __name__ == "__main__":
    data = json.loads(sys.argv[1])
    print(json.dumps(run(data["urls"], download=data.get("download", False),
                         negative_file=data.get("negative_file"), write_probe=data.get("write_probe", False),
                         temp_probe=data.get("temp_probe", False), required_method=data.get("required_method"))))
