"""QingYu-docs 的 Markdown 解析与索引构建（也被插件用于在线更新）。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import quote

BASE_URL = "https://wiki.aqcraft.cn/"
FM_RE = re.compile(r"^\ufeff?---\s*\n(.*?)\n---\s*\n", re.S)
HEAD_RE = re.compile(r"^(#{1,4})\s+(.*)\s*$")
LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
IMG_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
HTML_RE = re.compile(r"<[^>]+>")
TABLE_SEP = re.compile(r"^\s*\|?[\s:|-]+\|?\s*$")


def url_for(path: str, base: str = BASE_URL) -> str:
    """把仓库相对路径映射到站点路径。

    VitePress 的 srcDir 是仓库里的 `规则/`，所以这一层前缀要去掉；
    README.md 是首页，映射到 base 本身。
    """
    p = path.replace("\\", "/")
    if p.startswith("规则/"):
        p = p[len("规则/"):]
    if p in ("README.md", "index.md"):
        return base
    if p.endswith("index.md"):
        p = p[: -len("index.md")]
    elif p.endswith(".md"):
        p = p[:-3] + ".html"
    return base + quote(p, safe="/")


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


def split_frontmatter(text: str):
    m = FM_RE.match(text)
    if not m:
        return {}, text
    data = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            data[k.strip()] = v.strip().strip("\"'")
    return data, text[m.end():]


def parse_markdown(raw: str, rel: str, base: str = BASE_URL):
    fm, body = split_frontmatter(raw)
    chunks = []
    cur_title = fm.get("title") or ""
    cur_section = ""
    buf = []

    def flush():
        text = clean("\n".join(buf))
        if len(text) >= 20:
            chunks.append(
                {
                    "path": rel,
                    "url": url_for(rel, base),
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
            chunks.append(
                {
                    "path": rel,
                    "url": url_for(rel, base),
                    "title": cur_title or Path(rel).stem,
                    "section": "",
                    "text": t,
                }
            )
    return chunks


def build_from_dir(src: Path, out: Path, base: str = BASE_URL) -> int:
    chunks = []
    for p in sorted(Path(src).rglob("*.md")):
        raw = p.read_text(encoding="utf-8", errors="ignore")
        chunks.extend(parse_markdown(raw, p.relative_to(src).as_posix(), base))
    Path(out).write_text(json.dumps(chunks, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(chunks)