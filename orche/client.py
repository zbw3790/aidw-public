"""Select an installed Codex CLI by its reported executable version."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess

from .journal import RunError


VERSION = re.compile(r"codex-cli (\d+)\.(\d+)\.(\d+)(-[\w.-]+)?(?:\+[\w.-]+)?\Z", re.ASCII)


class ClientError(RunError):
    pass


def read_version(path, cwd=None):
    try:
        result = subprocess.run([path, "--version"], cwd=cwd, capture_output=True,
                                timeout=8, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ClientError("无法读取本机 Codex CLI 版本。") from error
    label = result.stdout.decode("utf-8", "replace").strip()
    if result.returncode or len(label) > 120 or not VERSION.fullmatch(label):
        raise ClientError("本机 Codex CLI 未返回有效版本。")
    return label


def file_stamp(path):
    stat = Path(path).stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def candidate_paths():
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    standalone = home / "packages/standalone"
    if local := os.environ.get("LOCALAPPDATA"):
        yield Path(local) / "Programs/OpenAI/Codex/bin/codex.exe"
    for folder in os.get_exec_path():
        if Path(folder).is_absolute():
            yield Path(folder) / "codex.exe"
    yield standalone / "current/bin/codex.exe"
    yield standalone / "current/codex.exe"
    yield from sorted(standalone.glob("releases/*/bin/codex.exe"))
    yield from sorted(standalone.glob("releases/*/codex.exe"))


@dataclass(frozen=True)
class Client:
    path: str
    version: str
    stamp: tuple

    def check(self):
        try:
            if file_stamp(self.path) == self.stamp:
                return
        except OSError:
            pass
        raise ClientError(f"执行所用 Codex CLI 已变更（{self.version}）。请等当前执行结束后刷新目录或重新打开工作台。")

    @property
    def stability(self):
        parts = VERSION.fullmatch(self.version)
        if parts.group(4):
            return None
        return tuple(int(parts.group(index)) for index in (1, 2, 3))


class ClientResolver:
    def __init__(self, explicit=None):
        self.explicit = explicit
        self.selected = None
        self.probes = {}

    def inspect(self, candidate):
        path = str(Path(candidate).expanduser().resolve(strict=True))
        stamp = file_stamp(path)
        result = self.probes.get(path)
        if result is None or result.stamp != stamp:
            result = Client(path, read_version(path), stamp)
            self.probes[path] = result
        return result

    def select(self, *, refresh=False):
        if self.selected is not None and not refresh:
            return self.selected
        self.selected = None
        if self.explicit is not None:
            try:
                self.selected = self.inspect(self.explicit)
            except (OSError, ClientError, RuntimeError, ValueError) as error:
                raise ClientError("--codex 指定的可执行文件不存在或无法读取版本，请核对完整路径。") from error
            return self.selected
        good = {}
        for candidate in candidate_paths():
            try:
                result = self.inspect(candidate)
            except (OSError, ClientError, RuntimeError, ValueError):
                continue
            if result.stability is not None:
                good.setdefault(os.path.normcase(result.path), result)
        if not good:
            raise ClientError("找不到可读取版本的稳定版 Codex CLI。请安装官方稳定版，或用 --codex 指定可执行文件路径。")
        self.selected = max(good.values(), key=lambda result: result.stability)
        return self.selected
