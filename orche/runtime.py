"""Identify the code serving this workbench and discover matching local instances."""
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from time import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .journal import project_key

VERSION = "v0.5.0-rc.4"
PRODUCT_VERSION = "v0.5.0"
SOURCE = Path(__file__).resolve().parents[1]


@lru_cache(maxsize=1)
def build():
    files = [SOURCE / name for name in ("Orchestrator.cmd", "README.md", "launch.py")]
    files.extend((SOURCE / "orche").glob("*.py"))
    files.extend(path for path in (SOURCE / "orche/static").iterdir() if path.is_file())
    manifest = {path.relative_to(SOURCE).as_posix(): sha256(path.read_bytes()).hexdigest() for path in files}
    digest = sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"version": VERSION, "product_version": PRODUCT_VERSION, "source": "sha256:" + digest}


def windows_listeners():
    if os.name != "nt":
        return []
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$processes = @(Get-CimInstance Win32_Process | Where-Object {
    $_.Name -in @('python.exe','pythonw.exe','python3.exe') -and $_.CommandLine -match 'launch\.py'
})
$matches = @(Get-NetTCPConnection -State Listen -LocalAddress 127.0.0.1 -ErrorAction SilentlyContinue |
 Where-Object OwningProcess -In $processes.ProcessId | ForEach-Object {
    $proc = $processes | Where-Object ProcessId -EQ $_.OwningProcess
    [pscustomobject]@{pid=$proc.ProcessId; port=$_.LocalPort; command=$proc.CommandLine}
 })
ConvertTo-Json -InputObject $matches -Compress
"""
    try:
        result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
                                check=True, timeout=5, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        return json.loads(result.stdout.decode("utf-8-sig"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def existing_workbench(journal):
    opener = build_opener(ProxyHandler({}), NoRedirect())
    expected = project_key(journal.root)
    local = os.environ.get("LOCALAPPDATA")
    default_root = journal.root == (Path(local) / "AIDW/M2R").resolve() if local else False
    paths = sorted((journal.root / "runs").glob("*/run.json"), key=lambda path: path.parent.name)
    samples = []
    for path in paths[:4]:
        try:
            state = journal.read(path.parent.name)
            samples.append({key: state[key] for key in ("id", "project", "workspace", "created_at")})
        except (OSError, ValueError, KeyError):
            continue
    for row in windows_listeners()[:12]:
        match = re.search(r'"([^"]+[/\\]launch\.py)"|([^\s"]+[/\\]launch\.py)(?=\s|$)', row["command"], re.I)
        script = Path(match[1] or match[2]) if match else None
        if not script or not (script.parent / "orche/workbench.py").is_file():
            continue
        url = f"http://127.0.0.1:{row['port']}"

        def fetch(path, token=None, limit=512000):
            headers = {"X-AIDW-Session": token} if token else {}
            with opener.open(Request(url + path, headers=headers), timeout=.4) as response:
                return response.read(limit)

        try:
            page = fetch("/", limit=32000)
            if not (session := re.search(rb'<meta name="aidw-session" content="([a-f0-9]{48})">', page)):
                continue
            token = session[1].decode("ascii")
            try:
                live = json.loads(fetch("/api/info", token))
                if live.get("pid") == row["pid"] and live.get("data_scope") == expected:
                    return {"url": url, "version": live.get("version", "版本未知")}
                continue
            except HTTPError as error:
                if error.code != 404 or not default_root:
                    continue
            # Old controllers have no data-root identifier. Require an actual
            # same-run readback instead of assuming every local port is ours.
            for sample in samples:
                try:
                    seen = json.loads(fetch("/api/run?id=" + sample["id"], token))["run"]
                except (OSError, ValueError, KeyError):
                    continue
                if all(seen.get(key) == value for key, value in sample.items()):
                    revision = script.parent.parent.parent.name if script.parent.parent.name == "frozen" else ""
                    return {"url": url, "version": f"M2S-dev {revision}" if revision.startswith("r0") else "旧版（版本未报告）"}
        except (OSError, ValueError, KeyError):
            continue
    return None


def instance(url, root):
    return {**build(), "url": url, "pid": os.getpid(), "started_at": time(), "data_scope": project_key(root)}
