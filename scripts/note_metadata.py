"""Read publication metadata from the local Zotero library without modifying it."""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from datetime import date
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener

ITEMS = "http://127.0.0.1:23119/api/users/0/items/"
LOCAL = build_opener(ProxyHandler({}))


def get_item(route: str):
    """Read a single item or a filtered page through Zotero's local API."""
    with LOCAL.open(ITEMS + route, timeout=5) as response:
        return json.load(response)


def title_key(title: str) -> str:
    """Ignore punctuation, case and line wrapping when checking a title."""
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", title).casefold()))


def match_item(title: str, source: str, key: str, url: str) -> dict:
    """Prefer the PDF's parent, then a unique title match, never the first search hit."""
    attachment = re.search(r"/storage/([A-Z0-9]{8})/", source)
    if key or attachment:
        try:
            item = get_item(key or attachment.group(1))
            if parent := item["data"].get("parentItem"):
                item = get_item(parent)
            if title_key(item["data"].get("title", "")) != title_key(title):
                raise ValueError("Zotero 条目与原题不符，请核对 PDF 版本和书目")
            return item
        except HTTPError as error:
            if key or error.code != 404:
                raise

    query = urlencode({"q": title, "limit": 100})
    matches = [
        row
        for row in get_item("top?" + query)
        if title_key(row["data"].get("title", "")) == title_key(title)
    ]
    if not matches:
        raise ValueError("Zotero 未找到同题书目")
    if len(matches) > 1:
        ids = set(re.findall(r"\b\d{4}\.\d{4,5}\b", url + " " + source))
        matches = [
            row
            for row in matches
            if (
                (url and row["data"].get("url") == url)
                or any(aid in row["data"].get("url", "") for aid in ids)
            )
        ]
        if len(matches) != 1:
            raise ValueError("Zotero 存在同题多版本，需用附件或 --zotero-key 消歧")
    return matches[0]


def publication_fields(item: dict) -> dict:
    """Keep Zotero's publication date precision, excluding import and access times."""
    data = item["data"]
    raw = item.get("meta", {}).get("parsedDate") or data.get("date", "")
    fields = {}
    match = re.fullmatch(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", raw.strip())
    if match:
        year, month, day = match.groups()
        date(int(year), int(month or 1), int(day or 1))
        fields.update(paper_date=raw.strip(), paper_year=int(year))
    venue = next(
        (
            data[k]
            for k in (
                "conferenceName",
                "proceedingsTitle",
                "publicationTitle",
                "repository",
                "bookTitle",
            )
            if data.get(k)
        ),
        "",
    )
    if venue and match and year not in venue:
        venue += " " + year
    fields["venue"] = venue
    fields["url"] = data.get("url") or (
        "https://doi.org/" + data["DOI"] if data.get("DOI") else ""
    )
    return fields


def zotero_fields(title: str, source: str, key: str, url: str) -> dict:
    """Report missing or ambiguous data without silently fabricating a publication date."""
    try:
        item = match_item(title, source, key, url)
        fields = publication_fields(item)
    except (OSError, ValueError) as error:
        print(f"Zotero 书目未核实：{error}", file=sys.stderr)
        return {}
    print(f"Zotero 书目 {item['key']}，发表日期 {fields.get('paper_date', '未提供')}")
    return fields
