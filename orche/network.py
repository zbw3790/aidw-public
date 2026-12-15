"""Request native networking while retaining each role's file policy."""
import json
from hashlib import sha256
import os
from pathlib import Path
import sys
from time import time

from .journal import RunError
from .client import file_stamp
from .network_probe import DEFAULT_URLS, PROXY_KEYS, host_for

MODES = ("inherit", "online", "offline")
WRITE_STAGES = {"develop", "test"}
ROLES = ("discussion", "plan", "develop", "review", "test", "observer")
READ_PROFILE = "aidw-read-only-online"


def role_stage(stage):
    return "plan" if stage in {"replan", "accept"} else stage


def workspace_id(path):
    return os.path.normcase(str(Path(path).resolve()))


def environment_id(executable, stage, workspace, env, extra_roots):
    home = Path(env.get("CODEX_HOME") or Path.home() / ".codex").resolve()
    path = Path(workspace).resolve()
    config = [home / name for name in ("config.toml", "requirements.toml")]
    config.extend(parent / ".codex/config.toml" for parent in (path, *path.parents))
    stamps = []
    for item in config:
        try:
            stamp = file_stamp(item)
        except FileNotFoundError:
            stamp = None
        stamps.append((workspace_id(item), stamp))
    bound_keys = PROXY_KEYS | {"codex_home", "ssl_cert_file", "ssl_cert_dir"}
    if stage in WRITE_STAGES:
        bound_keys |= {"temp", "tmp", "gradle_user_home", "cargo_home", "nuget_packages", "dotnet_cli_home",
                       "java_tool_options", "aidw_test_base"}
    relevant = {key.casefold(): value for key, value in env.items() if key.casefold() in bound_keys}
    facts = [workspace_id(executable), file_stamp(executable), stage, workspace_id(path), launch_policy(stage),
             [workspace_id(root) for root in extra_roots], stamps, relevant]
    return sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()


def mode(value):
    if value not in MODES:
        raise RunError("开发网络仅支持继承、允许联网或离线。")
    return value


def sandbox(stage):
    return "workspace-write" if stage in WRITE_STAGES else "read-only"


def flags(stage, choice):
    if stage not in WRITE_STAGES or choice == "inherit":
        return []
    return ["-c", "sandbox_workspace_write.network_access=" + ("true" if choice == "online" else "false")]


def launch_policy(stage):
    if stage in WRITE_STAGES:
        return ["-c", 'sandbox_mode="workspace-write"', *flags(stage, "online")]
    return ["-c", f'default_permissions="{READ_PROFILE}"',
            "-c", f'permissions.{READ_PROFILE}.filesystem={{":root"="read"}}',
            "-c", f"permissions.{READ_PROFILE}.network.enabled=true"]


def thread_policy(stage):
    return {"sandbox": "workspace-write"} if stage in WRITE_STAGES else {"permissions": READ_PROFILE}


def policy_fields(thread):
    actual = thread.get("sandbox") or {}
    return {"sandbox": actual.get("type"), "network_access": actual.get("networkAccess")}


def native_config(rpc, workspace, stop):
    readback = rpc.request("config/read", {"cwd": str(workspace), "includeLayers": True}, stop=stop)
    configuration = readback.get("config")
    if not isinstance(configuration, dict):
        raise ValueError("native_config_unavailable")
    limit_reply = rpc.request("configRequirements/read", {}, stop=stop)
    if "requirements" not in limit_reply:
        raise ValueError("native_requirements_unavailable")
    limits = limit_reply["requirements"]
    origins = [(row["name"].get("type") if isinstance(row.get("name"), dict) else row.get("name"))
               for row in readback.get("layers") or []]
    profiles = [key for key in ("default_permissions", "permissions", "profile") if configuration.get(key)]
    managed = [key for key in ("network", "network_proxy", "requirements") if configuration.get(key)]
    policy_present = bool(managed or limits or any(x in {"mdm", "requirements", "managed"} for x in origins))
    return {"config_layers": origins, "managed_configuration": policy_present,
            "profile_present": bool(profiles), "windows": (configuration.get("windows") or {}).get("sandbox"),
            "native_mode": configuration.get("sandbox_mode"), "approvals": configuration.get("approval_policy")}


def native_session(executable, stage, workspace, choice, env, stop, result, command=None, *, extra_roots=()):
    from .discussion_transport import RPC, app_command, cleanup
    from .winprocess import OwnedProcess, ProcessUnknown, StartFailure

    modern = choice == "default"
    args = (launch_policy(stage) if modern else
            ["-c", f'sandbox_mode="{sandbox(stage)}"', *flags(stage, choice)])
    args += ["-c", 'approval_policy="never"']
    if extra_roots:
        # The ordinary exec uses --add-dir for the Developer temporary directory.
        roots = json.dumps([str(path) for path in extra_roots], ensure_ascii=False)
        args += ["-c", f"sandbox_workspace_write.writable_roots={roots}"]
    if stop():
        result["status"] = "cancelled"
        return
    process = rpc = None
    phase = "launch"
    try:
        process = OwnedProcess.start(executable, args + app_command(), workspace,
                                     lambda _: None, env=env)
        rpc = RPC(process)
        phase = "initialize"
        rpc.request("initialize", {"clientInfo": {"name": "aidw_network", "version": "0.9.0"},
                                   "capabilities": {"experimentalApi": True}}, stop=stop)
        rpc.send({"method": "initialized"})
        phase = "native_config"
        result.update(native_config(rpc, workspace, stop))
        if not modern and (result["managed_configuration"] or result["profile_present"]):
            result["status"] = "native_policy_conflict" if choice != "inherit" else "native_policy_unverified"
            return
        phase = "thread/start"
        policy = thread_policy(stage) if modern else {"sandbox": sandbox(stage)}
        thread = rpc.request(phase, {"cwd": str(workspace), **policy,
                                     "approvalPolicy": "never", "ephemeral": True}, stop=stop)
        result.update(policy_fields(thread))
        expected = "workspaceWrite" if stage in WRITE_STAGES else "readOnly"
        if result["sandbox"] != expected or result["approvals"] != "never" or (
                modern and result["network_access"] is not True) or (
                not modern and stage in WRITE_STAGES and choice != "inherit" and
                result["network_access"] is not (choice == "online")):
            result["status"] = "native_policy_conflict"
            return
        result["status"] = "native_readback"
        if command is not None:
            phase = "command/exec"
            # No custom sandbox policy, approval or Windows output override.
            output = rpc.request(phase, {"cwd": str(workspace), "command": command, "timeoutMs": 98000},
                                 seconds=105, stop=stop)
            result["exit_status"] = output.get("exitCode")
            shape = json.loads(output.get("stdout") or "{}")
            if output.get("exitCode") != 0 or set(shape) - {
                    "network_disabled", "proxy_variables", "results", "local_write", "temp_write",
                    "external_write", "download", "observed_workspace", "observed_temp"}:
                result["status"] = "command_failed"
            else:
                result.update(shape)
                result["status"] = "observed" if isinstance(shape.get("results"), list) else "command_failed"
    except InterruptedError:
        result["status"] = "cancelled"
    except TimeoutError:
        result.update(status="timeout", phase=phase)
    except (OSError, ValueError, ProcessUnknown, StartFailure, TypeError, KeyError) as error:
        # Provider response text, environment values and configuration contents can contain secrets.
        result.update(status="native_unavailable", phase=phase,
                      error=type(error).__name__, code=getattr(error, "code", None))
    finally:
        if process is not None:
            if phase == "command/exec" and result.get("status") in {"cancelled", "timeout"}:
                # Closing stdin alone lets Windows App Server wait for the active command.
                try:
                    process.terminate()
                    result["job_termination_requested"] = True
                except (OSError, ProcessUnknown):
                    result["job_termination_requested"] = False
            if not cleanup(process, rpc, result):
                result.update(status="native_exit_unknown", phase=phase)


def validate_urls(urls):
    if not isinstance(urls, (list, tuple)) or not 1 <= len(urls) <= 7:
        raise RunError("请输入一到七个公开 HTTPS 地址。")
    for url in urls:
        try:
            host_for(url)
        except (TypeError, ValueError) as error:
            raise RunError("仅支持无凭据、无查询参数的公开 HTTPS 地址。") from error
    return list(urls)


def check(executable, version, stage, workspace, choice, env, stop, *, urls=DEFAULT_URLS,
          extra_roots=(), download=False, negative_file=None, scope=None, run=None, required_method=None):
    urls = validate_urls(urls)
    output = {"at": time(), "client": Path(executable).name, "client_version": version, "role": stage,
              "requested": "default" if choice == "default" else mode(choice),
              "workspace": str(workspace), "scope": scope, "run": run, "model_requests": 0}
    if required_method not in {None, "GET", "HEAD"}:
        raise RunError("仅支持以 GET 或 HEAD 复验公开 HTTPS 端点。")
    request = {"urls": urls, "download": download, "required_method": required_method, "write_probe": choice == "default",
               "temp_probe": choice == "default" and stage in WRITE_STAGES,
               "negative_file": str(negative_file) if negative_file else None}
    command = [sys._base_executable, "-I", "-B", "-X", "utf8",
               str(Path(__file__).with_name("network_probe.py")), json.dumps(request, ensure_ascii=True)]
    before = environment_id(executable, stage, workspace, env, extra_roots)
    native_session(executable, stage, workspace, choice, env, stop, output, command, extra_roots=extra_roots)
    after = environment_id(executable, stage, workspace, env, extra_roots)
    output.update(environment_id=before if before == after else None, finished_at=time())
    return output


def role_environment(stage, workspace, directory, *, create=False, managed=None):
    env = os.environ.copy()
    for key in tuple(env):
        if key.casefold() in {"aidw_slot_grant", "aidw_test_root", "aidw_test_base"}:
            env.pop(key)
    env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    if stage=="observer" and create:
        temporary=directory/"observer-temp"
        temporary.mkdir(exist_ok=True)
        env.update(TEMP=str(temporary),TMP=str(temporary))
    if stage not in WRITE_STAGES:
        return workspace, env, ()
    if managed is not None:
        workspace, temporary, roots, additions = managed
        for key in {*additions, "TEMP", "TMP"}:
            for old in [name for name in env if name.casefold() == key.casefold()]:
                env.pop(old)
        env.update(additions, TEMP=str(temporary), TMP=str(temporary))
        return workspace, env, roots
    if stage == "test":
        workspace = directory / "test-work"
        if create:
            workspace.mkdir(exist_ok=True)
    temporary = directory / "developer-temp" if stage == "develop" else workspace / "temp"
    if create:
        temporary.mkdir(exist_ok=True)
    env.update(TEMP=str(temporary), TMP=str(temporary))
    return workspace, env, (temporary,) if stage == "develop" else ()
