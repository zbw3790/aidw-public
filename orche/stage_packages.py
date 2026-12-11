"""Import one external stage plan into the existing project draft."""
from hashlib import sha256
from io import BytesIO
from pathlib import PurePosixPath, PureWindowsPath
import stat
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as CompressionError

from .attachment_reader import MAX_ENTRY
from .attachments import MAX_COUNT, MAX_FILE, MAX_MESSAGE, check_path, image_type, references, verify
from .journal import RunError
from .plans import check_text
from .settings import read_json, write_json

SUPPORT = ("PROJECT_BACKGROUND.md", "ROADMAP.md")
TEXT = {".md", ".markdown", ".txt", ".csv", ".json", ".yaml", ".yml", ".toml", ".xml", ".log"}
NATIVE = {".png", ".jpeg", ".jpg", ".webp"}


def decode(data, name):
    try:
        return data.decode("utf-8-sig")
    except UnicodeError as error:
        raise RunError(f"{name} 不是有效的 UTF-8。") from error


def entries(archive):
    members = archive.infolist()
    if not members or len(members) > 240 or sum(row.file_size for row in members) > MAX_MESSAGE:
        raise RunError("计划 ZIP 最多 240 个条目，解压后合计最多 80 MiB。")
    names, directories, files = set(), {}, {}
    for row in members:
        name = row.filename
        parts = name.removesuffix("/").split("/")
        if (row.orig_filename != name or len(name) > 240 or any(
            not part or part in {".", ".."} or part.rstrip(" .") != part
            or any(ord(ch) < 32 or ch in '\\:*?"<>|' for ch in part)
            or PureWindowsPath(part).is_reserved() for part in parts
        )):
            raise RunError("计划 ZIP 含无效或危险的成员路径。")
        mode = stat.S_IFMT(row.external_attr >> 16)
        if row.flag_bits & 1 or mode not in {0, stat.S_IFREG, stat.S_IFDIR} or (
            mode != 0 and (mode == stat.S_IFDIR) != row.is_dir()
        ) or row.external_attr & 0x400 or row.compress_type not in {ZIP_STORED, ZIP_DEFLATED}:
            raise RunError("计划 ZIP 含加密、链接或不支持的成员。")
        if row.file_size > MAX_FILE or row.file_size > max(1024 * 1024, row.compress_size * 200):
            raise RunError("计划 ZIP 单个条目超限，或解压膨胀比过高。")
        key = name.removesuffix("/").casefold()
        if key in names:
            raise RunError("计划 ZIP 含重复或大小写冲突的路径。")
        names.add(key)
        for index in range(1, len(parts) + int(row.is_dir())):
            directory = "/".join(parts[:index])
            if directories.setdefault(directory.casefold(), directory) != directory:
                raise RunError("计划 ZIP 含目录大小写冲突。")
        if not row.is_dir():
            files[key] = row
    if files.keys() & directories.keys():
        raise RunError("计划 ZIP 含同名文件和目录冲突。")
    return files


def inspect(archive):
    files = entries(archive)
    plans = [key for key in files if key.split("/")[-1] == "plan.md"]
    if len(plans) != 1 or plans[0].count("/") > 1:
        raise RunError("计划 ZIP 需要在根目录或单一包装目录提供唯一的 PLAN.md。也可导入普通 Markdown。")
    prefix = plans[0].removesuffix("plan.md")
    if prefix and any(not key.startswith(prefix) for key in files):
        raise RunError("ZIP 使用包装目录时，材料也须位于同一目录。")
    selected = {}
    for name in ("PLAN.md", *SUPPORT):
        if row := files.get(prefix + name.casefold()):
            if row.file_size > MAX_ENTRY:
                raise RunError(f"{name} 超过文本成员读取上限 4 MiB。")
            selected[name] = row.filename
    text = check_text(decode(archive.read(selected["PLAN.md"]), "PLAN.md"), "PLAN.md")
    support = {name: path for name, path in selected.items() if name != "PLAN.md"}
    for name, path in support.items():
        decode(archive.read(path), name)
    members, images = [], {}
    for key, row in files.items():
        if row.filename in selected.values():
            continue
        data = archive.read(row)  # bounded above, including CRC validation
        suffix = PurePosixPath(key).suffix
        if suffix in NATIVE and image_type(data[:16]):
            images[row.filename] = data
            access = "image"
        elif suffix in TEXT and len(data) <= MAX_ENTRY:
            decode(data, row.filename)
            access = "zip_text"
        else:
            access = "separate"
        members.append({"name": row.filename, "bytes": row.file_size, "access": access})
    return text, selected["PLAN.md"], support, members, images


def version_of(data):
    return sha256(data).hexdigest()


def import_plan(attachments, project, ident):
    row, path = attachments.original(project, ident)
    extension = PurePosixPath(row["name"]).suffix.lower()
    try:
        with path.open("rb") as stream:
            verify(stream, row)
            if extension == ".zip":
                with ZipFile(stream) as archive:
                    text, name, support, members, images = inspect(archive)
            elif extension in {".md", ".markdown"} and row["size"] <= MAX_ENTRY:
                text = check_text(decode(stream.read(), row["name"]), "PLAN.md")
                name, support, members, images = row["name"], {}, [], {}
            else:
                raise RunError("请选择不超过 4 MiB 的 UTF-8 Markdown 或标准 ZIP 计划包。")
    except (BadZipFile, CompressionError, RuntimeError, NotImplementedError, EOFError) as error:
        raise RunError("无法读取计划 ZIP。请检查压缩包完整性、格式及成员校验。") from error
    if len(images) + 1 > MAX_COUNT or row["size"] + sum(map(len, images.values())) > MAX_MESSAGE:
        raise RunError("计划包与独立图片超过 12 件或合计 80 MiB。请减少图片或单独上传所需材料。")

    lines = ["", "", "### 导入来源与材料索引", "",
             "以下索引用于定位原件。背景、路线和材料仅供参考，本阶段工作依据上方计划及已应用更新。",
             f"- 上传原件：{literal(row['name'])} · `aidw-attachment:{ident}`",
             f"- 导入计划：{literal(name)}"]
    for title, path in support.items():
        lines.append(f"- {title}：通过原 ZIP 的 member={literal(path)} 读取。")
    for member in members:
        path, access = member["name"], member["access"]
        if access == "image":
            bound = version_of(f"{ident}\0{path}".encode())[:32]
            member["attachment"] = bound
            hint = f"原生图片 `aidw-attachment:{bound}`"
        elif access == "zip_text":
            hint = "可按 member 读取 UTF-8 文本"
        else:
            hint = "已保留在 ZIP 中，需解包后从项目附件单独上传才能按原格式读取"
        lines.append(f"- {literal(path)}：{hint}。")
    draft = check_text(text + "\n".join(lines) + "\n", "附材料索引的 PLAN.md")
    for member in members:
        if bound := member.get("attachment"):
            data = images[member["name"]]
            attachments.upload(project, bound, member["name"].split("/")[-1], len(data), BytesIO(data))
    attachments.bind(project, references(draft))
    meta = {"id": ident, "name": row["name"], "sha256": row["sha256"], "kind": extension,
            "plan": name, "imported_plan_sha256": version_of(text.encode()), "support": support, "members": members}
    with attachments.journal.project(attachments.folder(project, ident), wait=True):
        write_json(metadata_path(attachments, project, ident), meta)
    return draft, meta


def metadata_path(attachments, project, ident):
    folder = attachments.folder(project, ident)
    return check_path(folder, folder / "stage-import.json")


def sources(attachments, project, bound):
    return [meta for row in bound if (meta := read_json(metadata_path(attachments, project, row["id"]), None))
            and (meta.get("id"), meta.get("sha256")) == (row["id"], row["sha256"])]


def literal(name):
    return "`" + name.replace("`", "＇") + "`"
