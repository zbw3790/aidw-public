"""Explicit native-role command for validating a bound Skill script."""
import base64
from pathlib import Path
import subprocess
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orche.skill_files import (artifact, bounded, canon, conditions_at, digest, load,
                               proposal, safe_path)

PREFIX = "AIDW_SKILL_OBSERVATION "
EXECUTE_BOUND = (
    "import sys;"
    "path=sys.argv[1];sys.argv=[path];"
    "exec(compile(sys.stdin.buffer.read(),path,'exec'),"
    "{'__name__':'__main__','__file__':path})"
)


def run(session, action):
    cwd = Path(session["cwd"])
    if cwd != Path.cwd().resolve() or session["role"] not in {"develop", "test"}:
        raise ValueError("技能脚本只能由绑定的写入角色在实际 cwd 执行。")
    if action == "verify":
        content, conditions, name = proposal(cwd, Path(session["proposal"]))
        script = safe_path(cwd, name)
    else:
        bound = session["assets"][action]
        content, expected = bound["content"], bound["conditions"]
        conditions = conditions_at(cwd, content["requires"])
        if expected != conditions:
            raise ValueError("当前执行目录的技能前置文件已变化。")
        script = Path(bound["script"])
        if safe_path(script.parent, script.name) != script:
            raise ValueError("绑定的技能脚本不可读。")
    script_hash = digest(content["script"].encode("utf-8"))
    script_bytes = bounded(script, 16000)
    if digest(script_bytes) != script_hash:
        raise ValueError("待执行脚本与绑定内容不符。")
    before = artifact(cwd, content["artifact"], missing=True)
    command = subprocess.run([sys._base_executable, "-I", "-B", "-X", "utf8", "-c", EXECUTE_BOUND, str(script)],
                             cwd=cwd, input=script_bytes, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             timeout=60, check=False)
    proof = {"action": action, "name": content["name"], "script_sha256": script_hash,
             "revision": digest(canon(content)), "conditions": conditions, "script_exit": command.returncode}
    if command.returncode != 0:
        return proof | {"status": "script_failed"}
    try:
        after = artifact(cwd, content["artifact"], expect=content["expect"])
        content_ok = after.pop("assertion")
        fresh = before != after
        unchanged = digest(bounded(script, 16000)) == script_hash and conditions_at(cwd, content["requires"]) == conditions
    except (OSError, ValueError):
        return proof | {"status": "artifact_unavailable"}
    return proof | {"status": "observed" if fresh and content_ok and unchanged else "assertion_failed",
                    "artifact_sha256": after["sha256"], "fresh": fresh, "assertion": content_ok}


def main():
    try:
        session = load(Path(sys.argv[1]), 450000)
        action = sys.argv[2]
        proof = run(session, action)
    except (IndexError, KeyError, OSError, ValueError, subprocess.TimeoutExpired) as failure:
        print(f"技能未取得可信结果（{type(failure).__name__}）。检查绑定、适用性与执行时限。")
        return 2
    proof["nonce"] = session["nonce"]
    print(PREFIX + base64.b64encode(canon(proof)).decode("ascii"), flush=True)
    return 0 if proof["status"] == "observed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
