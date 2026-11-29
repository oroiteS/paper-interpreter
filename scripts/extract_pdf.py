#!/usr/bin/env python3
"""Local 0-token PDF text extractor for paper-interpreter.

Extracts page-numbered plain text plus a lightweight Figure/Table index into
`./.append/<Paper Title>.txt` (relative to --out-dir, default `./.append`).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

JUNK_TITLE_PATTERNS = (
    r"^untitled\b",
    r"^microsoft\s+word\b",
    r"^latex\b",
    r"^arxiv[:\s]",
    r"\.(pdf|tex|dvi|docx?)$",
    r"^paper$",
    r"^manuscript$",
    r"^document\d*$",
)

CAPTION_RE = re.compile(
    r"^(Figure|Fig\.|Table|Algorithm)\s+(\d+[A-Za-z]?)\s*([:.\-\u2014])(.*)$",
    re.IGNORECASE,
)


def sanitize_filename(title: str, max_len: int = 140) -> str:
    """Convert a paper title into a safe, readable cross-platform filename stem."""
    cleaned = title.replace("\r", " ").replace("\n", " ").strip()
    cleaned = re.sub(r"\s*:\s*", " - ", cleaned)
    cleaned = re.sub(r'[\\/*?"<>|]', " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        cleaned = "untitled_paper"
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rsplit(" ", 1)[0].strip(" .") or cleaned[:max_len].strip(" .")
    return cleaned


def is_junk_title(candidate: str) -> bool:
    text = candidate.strip()
    if len(text) < 6 or len(text) > 260:
        return True
    lower = text.lower()
    for pat in JUNK_TITLE_PATTERNS:
        if re.search(pat, lower):
            return True
    return False


def detect_title_pymupdf(doc) -> str | None:
    meta_title = (doc.metadata or {}).get("title") or ""
    meta_title = re.sub(r"\s+", " ", meta_title).strip()
    if meta_title and not is_junk_title(meta_title):
        return meta_title

    if len(doc) == 0:
        return None

    page0 = doc[0]
    page_dict = page0.get_text("dict")
    spans: list[tuple[float, float, str]] = []
    page_height = page0.rect.height or 800.0

    for block in page_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            bbox = line.get("bbox", [0, 0, 0, 0])
            # Title is almost always in the top 45% of page 1
            if bbox[1] > page_height * 0.45:
                continue
            line_text_parts = []
            max_size = 0.0
            for span in line.get("spans", []):
                t = span.get("text", "").strip()
                if not t:
                    continue
                size = float(span.get("size", 0.0))
                max_size = max(max_size, size)
                line_text_parts.append(t)
            joined = " ".join(line_text_parts).strip()
            if joined and not re.match(r"^(arxiv:|preprint|proceedings|published as)", joined, re.I):
                spans.append((max_size, bbox[1], joined))

    if not spans:
        return None

    largest_size = max(s[0] for s in spans)
    title_lines = [text for size, _y, text in spans if size >= largest_size - 0.8]
    candidate = re.sub(r"\s+", " ", " ".join(title_lines)).strip()
    if candidate and not is_junk_title(candidate):
        return candidate
    return None


def extract_captions(pages: list[str]) -> list[str]:
    found: list[str] = []
    seen: set[tuple[str, str]] = set()
    for idx, text in enumerate(pages, start=1):
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        for i, ln in enumerate(lines):
            m = CAPTION_RE.match(ln)
            if not m:
                continue
            kind, num, sep, rest = m.groups()
            norm_kind = "Figure" if kind.lower().startswith("fig") else kind.capitalize()
            key = (norm_kind, num.upper())
            if key in seen:
                continue
            seen.add(key)
            snippet = rest.strip()
            if not snippet and i + 1 < len(lines):
                snippet = lines[i + 1]
            snippet = re.sub(r"\s+", " ", snippet)[:120]
            found.append(f"p.{idx}: {norm_kind} {num}{sep} {snippet}".rstrip())
    return found


def extract_with_pymupdf(pdf_path: Path) -> tuple[list[str], str | None, str]:
    import pymupdf

    doc = pymupdf.open(str(pdf_path))
    try:
        title = detect_title_pymupdf(doc)
        pages = [page.get_text("text").strip() for page in doc]
        return pages, title, "pymupdf"
    finally:
        doc.close()


def extract_with_pypdf(pdf_path: Path) -> tuple[list[str], str | None, str]:
    from pypdf import PdfReader

    reader = PdfReader(str(pdf_path))
    meta_title = ""
    if reader.metadata and getattr(reader.metadata, "title", None):
        meta_title = re.sub(r"\s+", " ", str(reader.metadata.title)).strip()
    title = meta_title if meta_title and not is_junk_title(meta_title) else None
    pages = [(page.extract_text() or "").strip() for page in reader.pages]
    return pages, title, "pypdf"


def extract_with_pdftotext(pdf_path: Path) -> tuple[list[str], str | None, str]:
    exe = shutil.which("pdftotext")
    if not exe:
        raise RuntimeError("pdftotext not found")
    proc = subprocess.run(
        [exe, str(pdf_path), "-"],
        check=True,
        capture_output=True,
        text=True,
    )
    raw_pages = proc.stdout.split("\x0c")
    if raw_pages and not raw_pages[-1].strip():
        raw_pages.pop()
    pages = [p.strip() for p in raw_pages]
    return pages, None, "pdftotext"


def extract_pdf(pdf_path: Path) -> tuple[list[str], str | None, str]:
    errors: list[str] = []
    for fn in (extract_with_pymupdf, extract_with_pypdf, extract_with_pdftotext):
        try:
            return fn(pdf_path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{fn.__name__}: {exc}")
    raise RuntimeError("All PDF extractors failed:\n  - " + "\n  - ".join(errors))


def download_pdf(url: str, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    parsed = urllib.parse.urlparse(url)
    base = Path(parsed.path).name or "downloaded_paper.pdf"
    if not base.lower().endswith(".pdf"):
        base += ".pdf"
    tmp_path = out_dir / f".tmp_{sanitize_filename(Path(base).stem, 80)}.pdf"
    req = urllib.request.Request(url, headers={"User-Agent": "paper-interpreter/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp, tmp_path.open("wb") as fh:
        shutil.copyfileobj(resp, fh)
    return tmp_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Extract page-numbered plain text from a paper PDF into ./.append/<Paper Title>.txt"
    )
    parser.add_argument("source", help="Local PDF path or http(s) PDF URL")
    parser.add_argument("--title", default=None, help="Explicit paper title for naming output file")
    parser.add_argument("--out-dir", default=".append", help="Output directory (default: ./.append)")
    parser.add_argument("--force", action="store_true", help="Overwrite existing extracted text file")
    args = parser.parse_args()

    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    is_url = args.source.startswith(("http://", "https://"))
    downloaded_tmp: Path | None = None
    if is_url:
        downloaded_tmp = download_pdf(args.source, out_dir)
        pdf_path = downloaded_tmp
    else:
        pdf_path = Path(args.source).expanduser().resolve()
        if not pdf_path.is_file():
            print(json.dumps({"error": f"PDF not found: {pdf_path}"}, ensure_ascii=False))
            return 1

    pages, detected_title, extractor = extract_pdf(pdf_path)
    raw_title = (args.title or "").strip() or detected_title or pdf_path.stem
    safe_stem = sanitize_filename(raw_title)

    saved_pdf_path: Path | None = None
    if downloaded_tmp is not None:
        saved_pdf_path = out_dir / f"{safe_stem}.pdf"
        if downloaded_tmp != saved_pdf_path:
            shutil.move(str(downloaded_tmp), str(saved_pdf_path))
        pdf_path = saved_pdf_path

    txt_path = out_dir / f"{safe_stem}.txt"
    captions = extract_captions(pages)
    total_chars = sum(len(p) for p in pages)
    avg_chars = total_chars / max(len(pages), 1)
    warnings: list[str] = []
    if len(pages) == 0 or avg_chars < 120:
        warnings.append(
            "Extracted text is unusually short; this PDF may be scanned or image-only and require OCR."
        )

    reused_existing = False
    if txt_path.exists() and not args.force:
        reused_existing = True
    else:
        header_lines = [
            f"Title: {raw_title}",
            f"Source: {args.source if is_url else str(pdf_path)}",
            f"Pages: {len(pages)}",
            f"Extractor: {extractor}",
        ]
        if captions:
            header_lines.append("Figures/Tables Index:")
            header_lines.extend(f"  - {c}" for c in captions)
        else:
            header_lines.append("Figures/Tables Index: (none detected)")
        if warnings:
            header_lines.append("Warnings:")
            header_lines.extend(f"  - {w}" for w in warnings)

        body_parts = ["\n".join(header_lines), ""]
        for i, page_text in enumerate(pages, start=1):
            body_parts.append(f"=== Page {i} ===")
            body_parts.append(page_text)
            body_parts.append("")

        txt_path.write_text("\n".join(body_parts), encoding="utf-8")

    summary = {
        "title": raw_title,
        "filename": txt_path.name,
        "output_path": str(txt_path),
        "downloaded_pdf": str(saved_pdf_path) if saved_pdf_path else None,
        "pages": len(pages),
        "total_chars": total_chars,
        "approx_tokens": round(total_chars / 4),
        "extractor": extractor,
        "reused_existing": reused_existing,
        "figures_tables_count": len(captions),
        "figures_tables_preview": captions[:20],
        "warnings": warnings,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
