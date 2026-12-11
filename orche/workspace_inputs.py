"""Explicit copy profiles, native tool cache keys and safe local directory identities."""
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import stat

from .journal import RunError
from .settings import read_json
from .storage_measure import reparse

PROFILE = ".aidw-workspace.json"
ADAPTERS = {"gradle": "GRADLE_USER_HOME", "cargo": "CARGO_HOME", "nuget": "NUGET_PACKAGES"}


class StorageBlocked(RunError):
    pass


def overlap(a, b):
    return a.is_relative_to(b) or b.is_relative_to(a)


def identity(path):
    info = path.lstat()
    if reparse(info) or not stat.S_ISDIR(info.st_mode) or not info.st_ino:
        raise StorageBlocked(f"目录身份无法确认 {path}")
    return [info.st_dev, info.st_ino]


def local_directory(value):
    path = Path(value)
    if (not path.is_absolute() or ".." in path.parts
            or (os.name == "nt" and not re.fullmatch(r"[A-Za-z]:\\", path.anchor))):
        raise StorageBlocked("工作数据目录必须是已有的本地绝对路径。")
    try:
        for parent in (*reversed(path.parents), path):
            identity(parent)
        return path.resolve(strict=True)
    except OSError as error:
        raise StorageBlocked(f"目录或卷不可用 {path.anchor}（{type(error).__name__}）。") from error


def relative(value):
    if not isinstance(value, str) or not value or any(c in value for c in ("\\", ":", "\x00")):
        raise StorageBlocked("输入路径须为工程内相对路径。")
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or ".." in path.parts or path.as_posix() != value:
        raise StorageBlocked("输入路径无效。")
    return path


def hash_file(path):
    if reparse(path.lstat()) or not path.is_file():
        raise StorageBlocked(f"无法核验输入文件 {path.name}。")
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def input_profile(project):
    path = project / PROFILE
    default = {"test": "manual", "exclude": [], "cache": None, "estimate_mib": 0,
               "base": None, "replay": None}
    if not path.exists() and not path.is_symlink():
        return default
    if reparse(path.lstat()) or path.stat().st_size > 32_768:
        raise StorageBlocked("工程工作资源配置不是普通小型文件。")
    value = read_json(path, {})
    if not isinstance(value, dict) or set(value) - default.keys():
        raise StorageBlocked("工程工作资源配置含未知字段。")
    profile = default | value
    if (profile["test"] not in ("manual", "reuse", "cold", "base") or type(profile["estimate_mib"]) is not int
            or not 0 <= profile["estimate_mib"] <= 65536):
        raise StorageBlocked("测试实例方式或空间估计无效。")
    excluded = profile["exclude"]
    if not isinstance(excluded, list) or len(excluded) > 100:
        raise StorageBlocked("排除清单无效。")
    for row in excluded:
        if (not isinstance(row, dict) or set(row) != {"path", "reason"}
                or not isinstance(row["reason"], str) or not row["reason"].strip()):
            raise StorageBlocked("每项排除需要准确路径和可再生理由。")
        if relative(row["path"]).parts[0].casefold() in (".git", PROFILE.casefold()):
            raise StorageBlocked("不能通过 profile 排除项目配置。")
    cache = profile["cache"]
    if cache is not None:
        if (not isinstance(cache, dict) or set(cache) - {"tool", "executable", "inputs", "version", "seed", "jvm_perf_data"}
                or cache.get("tool") not in tuple(ADAPTERS) or not isinstance(cache.get("executable"), str)
                or not isinstance(cache.get("version"), str) or not cache["version"].strip()
                or not isinstance(cache.get("inputs"), list) or not 1 <= len(cache["inputs"]) <= 100):
            raise StorageBlocked("缓存需要工具、可执行文件、版本及依赖输入清单。")
        for name in cache["inputs"]:
            key = relative(name).as_posix().casefold()
            if any(key == row["path"].casefold() or key.startswith(row["path"].casefold() + "/") for row in excluded):
                raise StorageBlocked("不能排除缓存身份绑定的必需输入。")
        if "seed" in cache:
            relative(cache["seed"])
        if "jvm_perf_data" in cache and (cache["tool"] != "gradle" or type(cache["jvm_perf_data"]) is not bool):
            raise StorageBlocked("JVM 性能数据开关仅适用于 Gradle。")
    if profile["base"] is not None:
        relative(profile["base"])
        if profile["test"] != "base":
            raise StorageBlocked("基础环境路径须使用 base 模式。")
    elif profile["test"] == "base":
        raise StorageBlocked("base 模式需要声明基础环境目录。")
    if profile["replay"] is not None:
        relative(profile["replay"])
    return profile


def cache_identity(profile, project, stage):
    cache = profile["cache"]
    if not cache:
        return None
    executable = Path(shutil.which(cache["executable"]) or cache["executable"]).resolve(strict=True)
    inputs = {}
    for name in cache["inputs"]:
        path = project / relative(name)
        if path.resolve(strict=True) != path:
            raise StorageBlocked("缓存输入经过了重解析路径。")
        inputs[name] = hash_file(path)
    seed = None
    if cache.get("seed"):
        directory = local_directory(str(project / relative(cache["seed"])))
        if not directory.is_relative_to(project):
            raise StorageBlocked("缓存种子须位于已绑定工程。")
        seed = {"path": str(directory), "identity": identity(directory),
                "sha256": copy_inputs(directory, directory, {"exclude": []}, copies=False, ignore_git=False)["sha256"]}
    return {"tool": cache["tool"], "version": cache["version"], "executable": str(executable),
            "tool_sha256": hash_file(executable), "inputs": inputs, "platform": platform.platform(),
            "architecture": platform.machine(), "role": stage, "seed": seed,
            "jvm_perf_data": cache.get("jvm_perf_data", False),
            "environment": {name: os.environ.get(name) for name in ("JAVA_HOME", "RUSTUP_TOOLCHAIN", "CARGO_BUILD_TARGET")}}


def copy_inputs(project, target, profile, *, copies=True, file_limit=None, byte_limit=None, ignore_git=True):
    """Copy and fingerprint plain input bytes. Never grant write access through links."""
    excludes = {row["path"].casefold() for row in profile["exclude"]}
    digest = sha256()
    count = size = 0

    def visit(source, destination):
        nonlocal count, size
        identity(source)
        if copies:
            destination.mkdir()
        for item in sorted(source.iterdir(), key=lambda entry: entry.name.casefold()):
            name = item.relative_to(project).as_posix()
            if (ignore_git and item.name.casefold() == ".git") or name.casefold() in excludes:
                continue
            meta = item.lstat()
            if reparse(meta):
                raise StorageBlocked(f"输入副本遇到重解析路径 {name}。")
            output = destination / item.name
            if stat.S_ISDIR(meta.st_mode):
                digest.update(b"D\0" + name.encode() + b"\n")
                visit(item, output)
            elif stat.S_ISREG(meta.st_mode):
                if (file_limit is not None and count >= file_limit
                        or byte_limit is not None and size + meta.st_size > byte_limit):
                    raise StorageBlocked("输入超出自动归档范围。")
                checksum = hash_file(item)
                if copies:
                    shutil.copy2(item, output)
                    if hash_file(output) != checksum:
                        raise StorageBlocked(f"输入文件在复制期间改变 {name}。")
                digest.update(b"F\0" + name.encode() + b"\0" + checksum.encode() + b"\n")
                count += 1
                size += meta.st_size
            else:
                raise StorageBlocked(f"输入副本遇到特殊文件 {name}。")
    visit(project, target)
    return {"source": str(project), "files": count, "bytes": size, "sha256": digest.hexdigest(),
            "exclude": profile["exclude"], "policy": "explicit" if profile["exclude"] else "all_except_git"}
