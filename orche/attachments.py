"""Project-scoped immutable originals and Markdown references."""
from hashlib import sha256
import mimetypes
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
from time import time

from .journal import RunError, project_key
from .settings import read_json, write_json

MAX_FILE = 32 * 1024 * 1024
MAX_MESSAGE = 80 * 1024 * 1024
MAX_COUNT = 12
IDENT = re.compile(r"[0-9a-f]{32}\Z")
REFERENCE = re.compile(r"aidw-attachment:([0-9a-f]{32})(?![0-9a-zA-Z])")
IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp"}


def references(text):
    return list(dict.fromkeys(REFERENCE.findall(text or "")))


def image_type(prefix):
    if prefix.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if prefix.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if prefix.startswith(b"RIFF") and prefix[8:12] == b"WEBP":
        return "image/webp"
    return None


def check_path(root, path):
    if path.resolve() != path or not path.is_relative_to(root):
        raise RunError("附件路径不属于当前工程材料目录。")
    return path


def verify(stream, row):
    if os.fstat(stream.fileno()).st_size != row["size"] or sha256_stream(stream) != row["sha256"]:
        raise RunError(f"附件原件已变化：{row['name']}")
    stream.seek(0)


def sha256_stream(stream):
    from hashlib import file_digest
    return file_digest(stream, "sha256").hexdigest()


class Attachments:
    def __init__(self, journal):
        self.journal = journal

    def root(self, project):
        return check_path(self.journal.root, self.journal.root / "attachments" / project_key(project))

    def folder(self, project, ident):
        if not isinstance(ident, str) or not IDENT.fullmatch(ident):
            raise RunError("附件编号无效。")
        root = self.root(project)
        return check_path(root, root / ident)

    def upload(self, project, ident, name, size, stream):
        if not isinstance(name, str) or not name.strip() or len(name) > 255 or name in {".", ".."} or any(
                ord(c) < 32 or c in '/\\:' for c in name):
            raise RunError("文件名无效，不能包含路径或控制字符。")
        if type(size) is not int or not 0 <= size <= MAX_FILE:
            raise RunError("每个附件最多 32 MiB。")
        folder = self.folder(project, ident)
        folder.mkdir(parents=True, exist_ok=True)
        extension = Path(name).suffix.lower()
        extension = extension if re.fullmatch(r"\.[a-z0-9]{1,12}", extension) else ".bin"
        target = check_path(folder, folder / ("original" + extension))
        record = check_path(folder, folder / "attachment.json")
        provisional = None
        try:
            content = sha256()
            prefix = b""
            remaining = size
            with NamedTemporaryFile(dir=folder, suffix=".pending", delete=False) as pending:
                provisional = Path(pending.name)
                while remaining:
                    block = stream.read(min(remaining, 256 * 1024))
                    if not block:
                        raise RunError("上传中断，原件未保存。可以重试此文件。")
                    prefix += block[:max(0, 16 - len(prefix))]
                    content.update(block)
                    pending.write(block)
                    remaining -= len(block)
                pending.flush()
                os.fsync(pending.fileno())
            image = image_type(prefix)
            row = {"id": ident, "name": name, "size": size, "sha256": content.hexdigest(), "project": str(project),
                   "file": target.name, "type": image or mimetypes.guess_type(name)[0] or "application/octet-stream",
                   "image": bool(image), "at": time()}
            with self.journal.project(folder, wait=True):
                prior = read_json(record, None)
                if prior:
                    if any(prior[key] != row[key] for key in ("name", "size", "sha256", "project")):
                        raise RunError("此上传编号已用于其他原件。")
                    with self.original(project, ident)[1].open("rb") as existing:
                        verify(existing, prior)
                    return public(prior)
                os.replace(provisional, target)
                write_json(record, row)
            return public(row)
        finally:
            if provisional:
                provisional.unlink(missing_ok=True)

    def original(self, project, ident):
        folder = self.folder(project, ident)
        row = read_json(check_path(folder, folder / "attachment.json"), None)
        if not row or row.get("project") != str(project) or row.get("id") != ident:
            raise RunError("此工程没有该附件。")
        if not re.fullmatch(r"original\.[a-z0-9]{1,12}", row.get("file", "")):
            raise RunError("附件原件路径无效。")
        path = check_path(folder, folder / row["file"])
        if not path.is_file():
            raise RunError(f"附件原件不可用：{row['name']}")
        return row, path

    def list(self, project):
        rows = []
        for record in self.root(project).glob("*/attachment.json"):
            try:
                row, path = self.original(project, record.parent.name)
                rows.append(public(row, available=path.stat().st_size == row["size"]))
            except (OSError, ValueError, KeyError):
                if record.resolve() == record and record.parent.resolve() == record.parent:
                    try:
                        row = read_json(record, None)
                        if row and row.get("project") == str(project):
                            rows.append(public(row, available=False))
                    except (OSError, ValueError, KeyError):
                        pass
        return sorted(rows, key=lambda row: row["at"], reverse=True)

    def bind(self, project, ids):
        if not isinstance(ids, list) or len(ids) > MAX_COUNT or len(set(str(item) for item in ids)) != len(ids):
            raise RunError("每次最多 12 个不同附件，合计最多 80 MiB。")
        bound = []
        for ident in ids:
            row, path = self.original(project, ident)
            with path.open("rb") as stream:
                verify(stream, row)
            bound.append(public(row) | {"path": str(path), "reader": str(Path(__file__).with_name("attachment_reader.py")),
                                        "reader_python": sys._base_executable})
        if sum(row["size"] for row in bound) > MAX_MESSAGE:
            raise RunError("所选原件合计超过 80 MiB。")
        return bound


def public(row, *, available=True):
    return {key: row[key] for key in ("id", "name", "size", "sha256", "type", "image", "at")} | {"available": available}
