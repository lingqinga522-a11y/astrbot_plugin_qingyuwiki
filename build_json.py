#!/usr/bin/env python3
"""把 QingYu-docs 的 Markdown 切成块，输出 docs.json（供插件内存检索）。"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from urllib.parse import quote

BASE_URL = "https://wiki.aqcraft.cn/"
FM_RE = re.compile(r"^\ufeff?---\s*\n(.*?)\n---\s*\n", re.S)
HEAD_RE = re.compile(r"^(#{1,4})\s+(.*)\s*$")
LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
IMG_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
HTML_RE = re.compile(r"<[^>]+>")
TABLE_SEP = re.compile(r"^\s*\|?[\s:|-]+\|?\s*$")


def url_for(path: str) -> str:
    p = path.replace("\\", "/")
    if p.endswith("index.md"):
        p = p[: -len("index.md")]
    elif p.endswith(".md"):
        p = p[:-3] + ".html"
    return BASE_URL + quote(p, safe="/")


def clean(text: str) -> str:
    text = IMG_RE.sub("", text)
    text = LINK_RE.sub(r"\1", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"[*_>#]", " ", text)
    text = TABLE_SEP.sub("", text)
    text = HTML_RE.sub(" ", text)
    text = text.replace("|", " ")
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def frontmatter(text: str):
    m = FM_RE.match(text)
    if not m:
        return {}, text
    data = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            data[k.strip()] = v.strip().strip("\"'")
    return data, text[m.end():]


def parse_file(path: Path, rel: str):
    raw = path.read_text(encoding="utf-8", errors="ignore")
    fm, body = frontmatter(raw)
    title = fm.get("title") or ""
    chunks = []
    cur_title = title
    cur_section = ""
    buf = []

    def flush():
        text = clean("\n".join(buf))
        if len(text) >= 20:
            chunks.append(
                {
                    "path": rel,
                    "url": url_for(rel),
                    "title": cur_title or Path(rel).stem,
                    "section": cur_section,
                    "text": text,
                }
            )

    for line in body.splitlines():
        m = HEAD_RE.match(line)
        if m:
            flush()
            buf = []
            level = len(m.group(1))
            h = clean(m.group(2))
            if level == 1:
                cur_title = h or cur_title
                cur_section = ""
            else:
                cur_section = h
            continue
        buf.append(line)
    flush()
    if not chunks:
        t = clean(body)
        if t:
            chunks.append({"path": rel, "url": url_for(rel),
                           "title": cur_title or Path(rel).stem, "section": "", "text": t})
    return chunks


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else "/tmp/qydocs"
    out = sys.argv[2] if len(sys.argv) > 2 else "docs.json"
    root = Path(src)
    chunks = []
    for p in sorted(root.rglob("*.md")):
        chunks.extend(parse_file(p, p.relative_to(root).as_posix()))
    with open(out, "w", encoding="utf-8") as f:
        json.dump(chunks, f, ensure_ascii=False, indent=1)
    print(f"{len(chunks)} chunks -> {out}")


if __name__ == "__main__":
    main()