#!/usr/bin/env python3
"""从纯 Markdown 模板创建精读笔记，保留已有笔记和全部手写区。"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections.abc import Iterator
from datetime import date
from itertools import count
from pathlib import Path

from note_metadata import zotero_fields

REFERENCES = Path(__file__).resolve().parent.parent / "references"
RESERVED = re.compile(
    r"CON|PRN|AUX|NUL|CLOCK\$|CONIN\$|CONOUT\$|COM[1-9]|LPT[1-9]", re.IGNORECASE
)


def words(text: str) -> list[str]:
    """沿用 Obsidian 模板的 Unicode 分词规则。"""
    text = unicodedata.normalize("NFC", text)
    return "".join(
        c if unicodedata.category(c)[0] in "LMN" else " " for c in text
    ).split()


def name_key(text: str) -> str:
    """统一比较目录名的大小写和分隔符。"""
    return "_".join(words(text)).lower()


def folder_name(title: str, abbr: str, names: set[str], review: bool) -> str:
    """优先用缩写，否则选最短可用标题前缀，冲突时追加序号。"""
    clean = re.sub(r'[/\\:*?"<>|]+', " ", unicodedata.normalize("NFC", abbr))
    clean = "_".join(clean.split()).strip(".")
    parts = words(title)
    if words(clean):
        base = clean
        if (
            not RESERVED.fullmatch(unicodedata.normalize("NFKC", base))
            and name_key(base) not in names
        ):
            return base
    else:
        for n in range(1, len(parts) + 1):
            base = "_".join(parts[:n])
            if RESERVED.fullmatch(unicodedata.normalize("NFKC", base)):
                continue
            if not any(name.startswith(base.lower()) for name in names):
                return base
    for number in count(1):
        candidate = f"{base}_{number}"
        key = name_key(candidate)
        if key not in names and not (
            review and any(name.startswith(key) for name in names)
        ):
            return candidate


def archived_folders(folder: Path) -> Iterator[Path]:
    """查找归档论文目录，不进入图片目录或笔记内部。"""
    if (folder / "note.md").is_file():
        yield folder
        return
    for child in folder.iterdir():
        if child.name != "img" and child.is_dir() and not child.is_symlink():
            yield from archived_folders(child)


def stored_title(note: Path) -> str:
    """只读取笔记头部的单行标题，兼容模板的 JSON 引号和普通文本。"""
    with note.open(encoding="utf-8-sig") as stream:
        if stream.readline().strip() != "---":
            return ""
        for line in stream:
            if line.strip() == "---":
                break
            if line.startswith("title:"):
                value = line.partition(":")[2].strip()
                if value.startswith('"'):
                    try:
                        return json.loads(value)
                    except json.JSONDecodeError:
                        return ""
                return value.strip("'").replace("''", "'")
    return ""


def metadata(args: argparse.Namespace) -> dict:
    """合并 Zotero 书目与模型从原文核实的字段，检查跨行代码链接。"""
    text = args.text.read_text(encoding="utf-8")
    header, _, paper = text.partition("=== Page 1 ===")
    source = re.search(r"^Source: (.+)$", header, re.MULTILINE)
    if not source or not paper.strip():
        raise ValueError("--text 需要 extract_pdf.py 输出的带来源及正文的文件")
    fields = zotero_fields(args.title, source[1], args.zotero_key, args.url)
    fields.setdefault("paper_date", None)
    if args.type == "Research":
        fields.setdefault("paper_year", None)
    else:
        fields.pop("paper_year", None)
    fields["title"] = args.title
    fields["venue"] = args.venue or fields.get("venue")
    fields["url"] = fields.get("url") or args.url
    fields["tags"] = list(dict.fromkeys(filter(None, args.tag)))
    if args.type == "Research":
        repo = args.code_repository.strip()
        if repo and (
            not re.fullmatch(r"https?://\S+", repo)
            or repo not in re.sub(r"\s+", "", paper)
        ):
            raise ValueError("代码链接须来自本文，请核对原文中的链接及换行")
        fields["abbreviation"] = args.abbr.strip()
        fields["code_repository"] = repo
        fields["benchmark"] = list(dict.fromkeys(filter(None, args.benchmark)))
    return fields


def fill_fields(content: str, fields: dict) -> tuple[str, list[str]]:
    """只替换头部的空字段，保留原有值、多行列表、换行格式和全部正文。"""
    lines = content.splitlines(keepends=True)
    if not lines or lines[0].lstrip("\ufeff").strip() != "---":
        raise ValueError("缺少 YAML 头部")
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise ValueError("缺少 YAML 结束标记")
    filled = []
    for i in range(1, end):
        key, sep, old = lines[i].partition(":")
        value = fields.get(key)
        if not sep or not value or old.strip() not in ("", '""', "''", "[]", "null"):
            continue
        if lines[i + 1].startswith((" ", "\t", "- ")):
            continue
        if key in ("start_date", "paper_date") and re.fullmatch(
            r"\d{4}-\d{2}-\d{2}", value
        ):
            rendered = value
        else:
            rendered = json.dumps(value, ensure_ascii=False)
        eol = "\r\n" if lines[i].endswith("\r\n") else "\n"
        lines[i] = f"{key}: {rendered}{eol}"
        filled.append(key)
    return "".join(lines), filled


def complete_note(note: Path, fields: dict) -> None:
    """仅为指定的同题笔记补空，重复执行不重写。"""
    original = note.read_bytes()
    updated, filled = fill_fields(original.decode("utf-8"), fields)
    if not filled:
        print(f"无可补字段，未修改 {note}")
        return
    if note.read_bytes() != original:
        raise ValueError("笔记已被编辑，请重新读取")
    note.write_bytes(updated.encode("utf-8"))
    print(f"已补填 {', '.join(filled)} {note}")


def main() -> None:
    """在指定库中复用同题笔记，或独占创建一份新笔记。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, default=Path.cwd())
    parser.add_argument("--type", choices=["Research", "Review"], required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument(
        "--text", type=Path, required=True, help="extract_pdf.py 生成的全文"
    )
    parser.add_argument("--zotero-key", default="", help="同题多版本时指定书目或附件键")
    parser.add_argument("--abbr", help="原文中的方法或项目简称，核实后确无则传空串")
    parser.add_argument(
        "--code-repository", help="论文明确标注的代码链接，确无则传空串"
    )
    parser.add_argument(
        "--benchmark", action="append", help="实际评测集，可重复，确无则传空串"
    )
    parser.add_argument(
        "--tag", action="append", required=True, help="论文主题标签，可重复"
    )
    parser.add_argument(
        "--fill-missing", type=Path, help="只补指定同题 note.md 的空字段"
    )
    parser.add_argument("--venue", default="")
    parser.add_argument("--url", default="")
    args = parser.parse_args()
    args.title = title = " ".join(args.title.split())
    abbr = (args.abbr or "").strip()
    kind = args.type.lower()
    if not words(title):
        parser.error("请提供包含文字或数字的论文标题")
    research_fields = (args.abbr, args.code_repository, args.benchmark)
    if kind == "research" and None in research_fields:
        parser.error(
            "请先核对原文并提供 --abbr、--code-repository、--benchmark，确无则传空串"
        )
    if kind == "review" and any(research_fields):
        parser.error("Review 模板不含 Research 专有字段")
    if args.zotero_key and not re.fullmatch(r"[A-Z0-9]{8}", args.zotero_key):
        parser.error("请使用 Zotero 的 8 位书目或附件键")
    if args.fill_missing:
        note = args.fill_missing.resolve()
        if (
            note.name != "note.md"
            or " ".join(stored_title(note).split()).casefold() != title.casefold()
        ):
            parser.error("指定笔记与论文标题不匹配，未修改")
        complete_note(note, metadata(args))
        return

    base = args.vault.resolve() / "paper" / kind
    reading, done = base / "reading", base / "done"
    new_review = kind == "review" and not reading.exists()
    if not done.is_dir() or (not new_review and not reading.is_dir()):
        parser.error(f"请核实笔记库路径，{base} 下需有 reading 和 done 目录")
    active = [] if new_review else list(reading.iterdir())
    folders = [path for path in active if path.is_dir()]
    folders.extend(archived_folders(done))
    for folder in folders:
        note = folder / "note.md"
        if (
            note.is_file()
            and " ".join(stored_title(note).split()).casefold() == title.casefold()
        ):
            print(f"已存在，未修改 {note}")
            return

    names = {name_key(folder.name) for folder in folders}
    if kind == "review":
        names.update(name_key(path.name) for path in [*active, *done.iterdir()])
    name = folder_name(title, abbr, names, kind == "review")
    if len(name.encode("utf-16-le")) > 360:
        parser.error("目录名超过 180 个 UTF-16 码元，请缩短标题或缩写")
    template = (REFERENCES / f"{kind}_note.md").read_text(encoding="utf-8")
    fields = metadata(args)
    fields["start_date"] = date.today().isoformat()
    content, filled = fill_fields(template, fields)
    missing = [key for key, value in fields.items() if not value]
    if missing:
        print("未确认，留空 " + ", ".join(missing))
    folder = reading / name
    if new_review:
        reading.mkdir()
    folder.mkdir()
    (folder / "img").mkdir()
    note = folder / "note.md"
    with note.open("x", encoding="utf-8") as stream:
        stream.write(content)
    print(f"已创建 {note}，已填 {', '.join(filled)}")


if __name__ == "__main__":
    main()
