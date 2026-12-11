"""Read bounded portions of stored engineering documents without extracting or executing them."""
import argparse
from itertools import islice
from pathlib import Path, PurePosixPath
import re
import sys
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

MAX_ENTRY = 4 * 1024 * 1024
MAX_OUTPUT = 32000


def safe_member(name):
    parts = PurePosixPath(name)
    return name and not parts.is_absolute() and ".." not in parts.parts and all(c not in name for c in "\\:\0")


def member(archive, name):
    if not safe_member(name):
        raise ValueError("拒绝读取危险的压缩包路径。")
    matches = [row for row in archive.infolist() if row.filename == name]
    if len(matches) != 1:
        raise ValueError("压缩包条目不存在或名称重复。")
    item = matches[0]
    if item.is_dir() or item.flag_bits & 1 or item.file_size > MAX_ENTRY or item.external_attr >> 16 & 0o170000 == 0o120000:
        raise ValueError("条目是目录、链接、加密内容或超过 4 MiB 的读取上限。")
    with archive.open(item) as stream:
        data = stream.read(MAX_ENTRY + 1)
    if len(data) != item.file_size:
        raise ValueError("压缩包条目长度不匹配。")
    return data


def xml(archive, name):
    data = member(archive, name)
    if any(token in data.replace(b"\0", b"").upper() for token in (b"<!DOCTYPE", b"<!ENTITY")):
        raise ValueError("此文档包含不支持的 XML 声明。")
    return ET.fromstring(data)


def text_nodes(element, name):
    return element.findall(".//{*}" + name)


def zip_content(path, kind, start, count, requested, sheet):
    with ZipFile(path) as archive:
        if kind == ".zip":
            if requested:
                value = member(archive, requested).decode("utf-8-sig", "strict")
                return [f"{requested}:{i} {line}" for i, line in enumerate(value.splitlines(), 1) if start <= i < start + count]
            return [f"{row.filename} ({row.file_size} bytes)" if safe_member(row.filename) else "[危险路径已跳过]"
                    for row in archive.infolist()[start - 1:start - 1 + count]]
        if kind == ".docx":
            data = xml(archive, "word/document.xml")
            paragraphs = text_nodes(data, "p")
            return [f"段落 {i}: " + "".join(node.text or "" for node in text_nodes(paragraph, "t"))
                    for i, paragraph in enumerate(paragraphs, 1) if start <= i < start + count]
        if kind == ".pptx":
            names = sorted((name for name in archive.namelist() if re.fullmatch(r"ppt/slides/slide[1-9][0-9]*\.xml", name)),
                           key=lambda name: int(re.search(r"(\d+)\.xml$", name)[1]))
            return [f"幻灯片 {i}: " + " | ".join(node.text or "" for node in text_nodes(xml(archive, name), "t"))
                    for i, name in enumerate(names, 1) if start <= i < start + count]
        workbook = xml(archive, "xl/workbook.xml")
        sheets = list(text_nodes(workbook, "sheet"))
        if sheet is None:
            return ["工作表: " + " | ".join(node.get("name", "") for node in sheets)]
        selected = next((node for node in sheets if node.get("name") == sheet), None)
        if selected is None:
            raise ValueError("未找到指定工作表。")
        rel = next((value for key, value in selected.attrib.items() if key.endswith("}id")), None)
        relationships = xml(archive, "xl/_rels/workbook.xml.rels")
        target = next((entry.get("Target", "") for entry in relationships if entry.get("Id") == rel
                       and entry.get("TargetMode") != "External"), "")
        name = target.lstrip("/") if target.startswith("/xl/") else "xl/" + target
        data = xml(archive, name)
        strings = []
        if "xl/sharedStrings.xml" in archive.namelist():
            strings = ["".join(t.text or "" for t in text_nodes(item, "t"))
                       for item in text_nodes(xml(archive, "xl/sharedStrings.xml"), "si")]
        output = []
        for row in text_nodes(data, "row"):
            number = int(row.get("r", 0))
            if not start <= number < start + count:
                continue
            cells = []
            for cell in text_nodes(row, "c"):
                value = cell.findtext("{*}v") or ""
                if cell.get("t") == "s" and value:
                    value = strings[int(value)]
                elif cell.get("t") == "inlineStr":
                    value = "".join(node.text or "" for node in text_nodes(cell, "t"))
                cells.append(cell.get("r", "?") + "=" + value)
            output.append(f"{sheet} 行 {number}: " + " | ".join(cells))
        return output


def read_portion(path, start, count, requested=None, sheet=None):
    kind = path.suffix.lower()
    if kind in {".zip", ".docx", ".xlsx", ".pptx"}:
        lines = zip_content(path, kind, start, count, requested, sheet)
    elif kind == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as error:
            raise ValueError("PDF 文本读取需要当前本机 Python 的 pypdf 模块。") from error
        reader = PdfReader(path)
        if reader.is_encrypted:
            raise ValueError("PDF 已加密。")
        lines = [f"第 {number + 1} 页：\n" + (reader.pages[number].extract_text() or "[未发现可提取文本，可能为扫描页]")
                 for number in range(start - 1, min(len(reader.pages), start - 1 + count))]
    else:
        with path.open(encoding="utf-8-sig") as stream:
            lines = [f"{i}: {line.rstrip()}" for i, line in enumerate(islice(stream, start - 1, start - 1 + count), start)]
    text = "\n".join(lines)
    return text[:MAX_OUTPUT] + ("\n[输出达到本次上限，请缩小范围]" if len(text) > MAX_OUTPUT else "")


def main():
    decoder = argparse.ArgumentParser(description=__doc__)
    decoder.add_argument("path", type=Path)
    decoder.add_argument("--start", type=int, default=1)
    decoder.add_argument("--count", type=int, default=20)
    decoder.add_argument("--member", dest="requested")
    decoder.add_argument("--sheet")
    options = decoder.parse_args()
    if not 1 <= options.start <= 200000 or not 1 <= options.count <= 200:
        decoder.error("读取起点 1–200000，每次最多 200 行、页或条目")
    try:
        print(read_portion(**vars(options)))
    except (OSError, ValueError, ET.ParseError, BadZipFile, KeyError, IndexError) as error:
        print(f"本次读取未完成：{error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
