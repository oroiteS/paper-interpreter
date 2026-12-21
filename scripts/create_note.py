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

REFERENCES = Path(__file__).resolve().parent.parent / "references"
RESERVED = re.compile(r"CON|PRN|AUX|NUL|CLOCK\$|CONIN\$|CONOUT\$|COM[1-9]|LPT[1-9]", re.I)


def words(text: str) -> list[str]:
    """沿用 Obsidian 模板的 Unicode 分词规则。"""
    text = unicodedata.normalize("NFC", text)
    return "".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in text).split()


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
        if not RESERVED.fullmatch(unicodedata.normalize("NFKC", base)) and name_key(base) not in names:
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
        if key not in names and not (review and any(name.startswith(key) for name in names)):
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


def render_note(kind: str, title: str, abbr: str, venue: str, url: str) -> str:
    """只替换 frontmatter 中的动态字段，正文直接沿用模板。"""
    template = (REFERENCES / f"{kind}_note.md").read_text(encoding="utf-8")
    head, body = template.split("\n---\n", 1)
    fields = {"title": title, "venue": venue, "url": url}
    if abbr:
        fields["abbreviation"] = abbr
    for key, value in fields.items():
        head = head.replace(f"\n{key}:\n", f"\n{key}: {json.dumps(value, ensure_ascii=False)}\n")
    head = head.replace("\nstart_date:\n", f"\nstart_date: {date.today().isoformat()}\n")
    return head + "\n---\n" + body


def main() -> None:
    """在指定库中复用同题笔记，或独占创建一份新笔记。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, default=Path.cwd())
    parser.add_argument("--type", choices=["Research", "Review"], required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--abbr", default="")
    parser.add_argument("--venue", default="")
    parser.add_argument("--url", default="")
    args = parser.parse_args()
    title = " ".join(args.title.split())
    abbr = args.abbr.strip()
    kind = args.type.lower()
    if not words(title):
        parser.error("请提供包含文字或数字的论文标题")
    if abbr and kind == "review":
        parser.error("只有 Research 接受缩写")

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
        if note.is_file() and " ".join(stored_title(note).split()).casefold() == title.casefold():
            print(f"已存在，未修改 {note}")
            return

    names = {name_key(folder.name) for folder in folders}
    if kind == "review":
        names.update(name_key(path.name) for path in [*active, *done.iterdir()])
    name = folder_name(title, abbr, names, kind == "review")
    if len(name.encode("utf-16-le")) > 360:
        parser.error("目录名超过 180 个 UTF-16 码元，请缩短标题或缩写")
    content = render_note(kind, title, abbr, args.venue.strip(), args.url.strip())
    folder = reading / name
    if new_review:
        reading.mkdir()
    folder.mkdir()
    (folder / "img").mkdir()
    note = folder / "note.md"
    with note.open("x", encoding="utf-8") as stream:
        stream.write(content)
    print(f"已创建 {note}")


if __name__ == "__main__":
    main()
