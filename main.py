"""清屿 Wiki 问答插件。

索引 QingYu-docs 的 Markdown，群内提问返回「答案片段 + 原文链接」。
不做生成式回答，避免编造；只给检索到的一手内容。

指令：
    /wiki <关键词>     检索文档
    /wiki update       重建索引（管理员）
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

import aiohttp

from astrbot.api import AstrBotConfig, logger
from astrbot.api import message_components as Comp
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star

try:
    from .builder import parse_markdown
except ImportError:  # pragma: no cover
    from builder import parse_markdown

try:
    from astrbot.api.star import StarTools
except Exception:  # pragma: no cover
    StarTools = None  # type: ignore[assignment]

PLUGIN_NAME = "astrbot_plugin_qingyuwiki"
TREE_API = "https://api.github.com/repos/MCQingYu-Team/QingYu-docs/git/trees/main?recursive=1"
RAW_BASE = "https://raw.githubusercontent.com/MCQingYu-Team/QingYu-docs/main/"


# --------------------------------------------------------------------------- #
# 配置
# --------------------------------------------------------------------------- #
@dataclass
class WikiConfig:
    top_k: int = 3
    snippet_len: int = 140
    wiki_base: str = "https://wiki.aqcraft.cn/"
    admin_ids: tuple[str, ...] = ()
    use_llm: bool = True
    max_context_chars: int = 2400


def _load_config(raw: dict | None) -> WikiConfig:
    raw = dict(raw or {})
    ids = str(raw.get("admin_ids", "") or "").replace("，", ",")
    return WikiConfig(
        top_k=max(1, int(raw.get("top_k", 3) or 3)),
        snippet_len=max(60, int(raw.get("snippet_len", 140) or 140)),
        wiki_base=str(raw.get("wiki_base", "https://wiki.aqcraft.cn/") or "").rstrip("/") + "/",
        admin_ids=tuple(x.strip() for x in ids.split(",") if x.strip()),
        use_llm=bool(raw.get("use_llm", True)),
        max_context_chars=max(500, int(raw.get("max_context_chars", 2400) or 2400)),
    )


# --------------------------------------------------------------------------- #
# 检索
# --------------------------------------------------------------------------- #
def grams(text: str) -> set[str]:
    """ASCII 词 + 中文 bigram，避免依赖分词器。"""
    text = text.lower()
    out: set[str] = set()
    for part in re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]+", text):
        if part.isascii():
            out.add(part)
        else:
            if len(part) == 1:
                out.add(part)
            else:
                out.update(part[i : i + 2] for i in range(len(part) - 1))
    return out


class WikiIndex:
    def __init__(self, docs: list[dict]):
        self.docs = docs
        self.n = len(docs)
        self.df: dict[str, int] = {}
        self.grams_cache: list[set[str]] = []
        for d in docs:
            g = grams(f"{d['title']} {d['section']} {d['text']}")
            self.grams_cache.append(g)
            for x in g:
                self.df[x] = self.df.get(x, 0) + 1

    def search(self, query: str, k: int = 3):
        qg = grams(query)
        if not qg:
            return []
        scored = []
        for i, d in enumerate(self.docs):
            body = d["text"]
            head = f"{d['title']} {d['section']}"
            score = 0.0
            for g in qg:
                tf = body.count(g)
                th = head.count(g)
                if not tf and not th:
                    continue
                idf = math.log((self.n + 1) / (self.df.get(g, 1) + 1)) + 1.0
                score += (tf + 2.5 * th) * idf
            if score > 0:
                scored.append((score, i))
        scored.sort(key=lambda x: -x[0])
        return [(s, self.docs[i]) for s, i in scored[:k]]

    @staticmethod
    def snippet(text: str, query: str, width: int = 140) -> str:
        qg = grams(query)
        pos = -1
        for g in qg:
            p = text.find(g)
            if p >= 0 and (pos < 0 or p < pos):
                pos = p
        if pos < 0:
            pos = 0
        start = max(0, pos - width // 3)
        end = min(len(text), start + width)
        s = text[start:end].replace("\n", " ").strip()
        if start > 0:
            s = "…" + s
        if end < len(text):
            s = s + "…"
        return s


# --------------------------------------------------------------------------- #
# 插件
# --------------------------------------------------------------------------- #
class QingyuWikiPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig | None = None):
        super().__init__(context)
        self.cfg = _load_config(dict(config) if config else None)
        self.plugin_dir = Path(__file__).parent
        try:
            self.data_dir = Path(StarTools.get_data_dir(self.name)) if StarTools else self.plugin_dir / "data"
        except Exception:
            self.data_dir = self.plugin_dir / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.index_file = self.data_dir / "docs.json"
        bundled = self.plugin_dir / "docs.json"
        if bundled.exists():
            # 插件目录里的索引视为发布版本：比数据目录新就覆盖，
            # 避免升级后仍旧读取旧的 docs.json（旧 URL 映射）。
            try:
                need_copy = (
                    not self.index_file.exists()
                    or bundled.stat().st_mtime > self.index_file.stat().st_mtime
                )
            except OSError:
                need_copy = True
            if need_copy:
                self.index_file.write_text(
                    bundled.read_text(encoding="utf-8"), encoding="utf-8"
                )
        self.index = WikiIndex(self._load_docs())
        logger.info(f"[{PLUGIN_NAME}] 已加载，{len(self.index.docs)} 个文档块")

    def _load_docs(self) -> list[dict]:
        try:
            return json.loads(self.index_file.read_text(encoding="utf-8"))
        except Exception:
            logger.warning(f"[{PLUGIN_NAME}] 索引不存在或损坏：{self.index_file}")
            return []

    def _is_admin(self, event: AstrMessageEvent) -> bool:
        if str(event.get_sender_id()) in self.cfg.admin_ids:
            return True
        try:
            return bool(event.is_admin())
        except Exception:
            return False

    # ------------------------------------------------ 指令
    @filter.command("wiki", alias={"查文档", "维基"})
    async def cmd_wiki(self, event: AstrMessageEvent):
        """检索清屿服务器文档，例如：/wiki 怎么进服"""
        payload = _payload(event.message_str)
        if not payload:
            yield _md_result(
                event,
                "## 清屿 Wiki\n\n"
                "发送 `/wiki <关键词>` 检索文档，例如：\n"
                "- `/wiki 怎么进服`\n"
                "- `/wiki 地铁乘车`\n"
                "- `/wiki 处罚 语言类`",
            )
            return

        if payload.lower() in ("update", "更新", "重建"):
            if not self._is_admin(event):
                return
            yield _md_result(event, "正在重建索引，稍等…")
            try:
                n = await self._update_index()
                yield _md_result(event, f"索引已更新，共 **{n}** 个文档块。")
            except Exception as exc:
                logger.exception(f"[{PLUGIN_NAME}] 更新失败")
                yield _md_result(event, f"更新失败：{exc}")
            return

        if not self.index.docs:
            yield _md_result(event, "索引为空，管理员可发送 `/wiki update` 重建。")
            return

        hits = self.index.search(payload, self.cfg.top_k)
        if not hits:
            yield _md_result(
                event,
                f"没找到「{payload}」。\n\n换个关键词试试，或者看完整文档：{self.cfg.wiki_base}",
            )
            return

        answer = await self._generate(event, payload, hits) if self.cfg.use_llm else None
        if answer:
            quote = self.index.snippet(hits[0][1]["text"], payload, 90)
            yield _md_result(
                event,
                f"## {payload}\n\n{answer}\n\n> 原文：{quote}",
                self._sources_row(hits),
            )
            return

        # 回退：不生成，直接给检索片段
        lines = [f"## 检索「{payload}」", ""]
        for i, (_, d) in enumerate(hits, 1):
            head = d["title"] + (f" › {d['section']}" if d["section"] else "")
            snip = self.index.snippet(d["text"], payload, self.cfg.snippet_len)
            lines.append(f"**{i}. {head}**")
            lines.append(f"> {snip}")
            lines.append(f"[查看原文]({d['url']})")
            lines.append("")
        lines.append(f"*来源：{self.cfg.wiki_base}*")
        yield _md_result(event, "\n".join(lines))

    async def _generate(self, event: AstrMessageEvent, query: str, hits) -> str | None:
        """基于检索结果调用当前会话的模型生成回答；失败返回 None。"""
        umo = str(getattr(event, "unified_msg_origin", "") or "")
        try:
            provider = self.context.get_using_provider(umo=umo)
        except Exception:
            provider = None
        if provider is None:
            return None

        parts = []
        total = 0
        for i, (_, d) in enumerate(hits[:2], 1):
            # 只给命中位置附近的段落，减少无关内容导致的误读
            seg = self.index.snippet(d["text"], query, 320)
            seg = seg.strip("…")
            block = f"[{i}] {d['title']} / {d['section']}\n{seg}"
            remain = self.cfg.max_context_chars - total
            if remain <= 0:
                break
            parts.append(block[:remain])
            total += min(len(block), remain)
        if not parts:
            return None

        system = (
            "你是清屿服务器的文档助手。规则：\n"
            "1. 只使用资料中明确写出的内容回答，不要推测、不要补充资料外的常识。\n"
            "2. 资料没写就回答「文档里没有提到这个」，不要编。\n"
            "3. 回答不超过 4 行，能用原文措辞就用原文措辞。\n"
            "4. 不要输出「根据资料」之类的套话，直接说结论。"
        )
        prompt = (
            "资料：\n\n" + "\n\n".join(parts) +
            f"\n\n问题：{query}\n\n依据资料回答。"
        )
        try:
            try:
                resp = await provider.text_chat(
                    prompt=prompt, system_prompt=system, temperature=0.2
                )
            except TypeError:
                resp = await provider.text_chat(prompt=prompt, system_prompt=system)
            text = (getattr(resp, "completion_text", "") or "").strip()
            return text or None
        except Exception:
            logger.exception(f"[{PLUGIN_NAME}] 模型生成失败，回退到检索片段")
            return None

    @staticmethod
    def _sources_row(hits) -> Comp.ActionRow:
        buttons = []
        for i, (_, d) in enumerate(hits, 1):
            name = (d.get("section") or d.get("title") or "文档").strip()
            if len(name) > 10:
                name = name[:9] + "…"
            label = f"原文{i}｜{name}"
            buttons.append(
                Comp.Button(
                    id=f"qywiki:src:{i}",
                    label=label[:20],
                    action=Comp.Button.UrlAction(url=d["url"]),
                    style=Comp.Button.Style.PRIMARY if i == 1 else Comp.Button.Style.DEFAULT,
                )
            )
        return Comp.ActionRow(buttons=buttons, fallback_text="原文链接见上一条消息")

    # ------------------------------------------------ 更新
    async def _update_index(self) -> int:
        timeout = aiohttp.ClientTimeout(total=60)
        headers = {"User-Agent": "astrbot-qingyuwiki", "Accept": "application/vnd.github+json"}
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            async with session.get(TREE_API) as resp:
                tree = await resp.json()
            mds = [e["path"] for e in tree.get("tree", []) if e.get("type") == "blob" and e["path"].endswith(".md")]
            chunks = []
            for path in mds:
                async with session.get(RAW_BASE + path) as r:
                    if r.status != 200:
                        continue
                    raw = await r.text()
                chunks.extend(parse_markdown(raw, path, self.cfg.wiki_base))
        self.index_file.write_text(json.dumps(chunks, ensure_ascii=False, indent=1), encoding="utf-8")
        self.index = WikiIndex(chunks)
        return len(chunks)


def _payload(message: str) -> str:
    text = (message or "").strip()
    parts = text.split(maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


def _md_result(event: AstrMessageEvent, text: str, *rows: Comp.ActionRow):
    chain = [Comp.Plain(text), *rows] if rows else [Comp.Plain(text)]
    result = event.chain_result(chain)
    result.use_markdown(True)
    return result