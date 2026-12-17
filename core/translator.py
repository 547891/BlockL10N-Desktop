"""AI 翻译引擎：批次、术语、占位符校验、二次审校。"""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from .ai import AIClient, AIError, extract_json, normalize_translations
from .util import mask_placeholders, placeholder_signature, unmask_placeholders

TARGET_NAME = {"zh_CN": "简体中文（中国大陆）", "zh_TW": "繁體中文（台灣）"}

LANG_STYLE = {
    "zh_TW": "使用台灣慣用語與字形（設定、儲存、介面、伺服器、資訊），不得出現簡化字。",
    "zh_CN": "使用《我的世界》官方简体中文译名与大陆常用表述。",
}

SYSTEM_PROMPT = """你是「译方块」的资深游戏本地化译者，专门翻译 Minecraft Java 版 / 基岩版的模组、地图、资源包文本。
你只输出 JSON，不输出解释、前言或 Markdown 代码块。

硬性规则：
1. 必须逐条翻译 entries 里的每一条 text，一条都不能漏，不能合并、拆分或新增条目。
2. [[#0#]]、[[#1#]] 这类标记是占位符、颜色码或格式码，必须原样保留，数量和位置不得改变。
3. 保留原文的换行、标点层级与语气；不要给代码、命令、路径加中文标点。
4. 资源路径（modid:path）、命令、UUID、URL、代码标识符保持原样，不翻译。
5. 使用《我的世界》官方中文译名；术语表优先级最高，出现术语表词条时必须使用给定译名。
6. 精翻标准：物品/方块/生物名简洁准确；进度、手册、剧情文案通顺且有文学感；UI 文案短而自然；对话符合角色口吻；不逐字硬译，不留英文残句，不翻译出原文没有的信息。
7. 如果原文本身就是中文、或确实只是符号/编号，原样返回。

输出格式（必须是合法 JSON）：{"translations":{"<id>":"<译文>"}}"""

REVIEW_PROMPT = """你是中文游戏本地化审校编辑。逐条比较原文与初译，修正误译、漏译、生硬直译、术语不一致和占位符问题。
要求：保持原意与信息量，UI 文案尽量不比原文长太多，语气自然，符合《我的世界》官方中文风格。
占位符 [[#0#]] 等必须原样保留。只输出 JSON：{"translations":{"<id>":"<修订后的译文>"}}。
即使初译已经很好，也要把该条原样返回，保证每一条都有输出。"""

AUTO_TERM_PROMPT = """你是 Minecraft 本地化术语专家。下面是一批待翻译文本，请提取其中需要统一译名的专有名词、生物/物品/方块名、玩法术语（最多 30 个）。
只输出 JSON：{"terms":[{"en":"英文原词","zh":"推荐中文译名"}]}。忽略普通词汇和句子片段。"""


def _short_path(p: str, limit: int = 72) -> str:
    return p if len(p) <= limit else "…" + p[-limit:]


def is_unchanged(src: str, dst: str) -> bool:
    return src.strip() == dst.strip()


def looks_english(s: str) -> bool:
    return bool(re.search(r"[A-Za-z]{3,}", s))


class TranslationEngine:
    def __init__(self, ctx: dict):
        self.ctx = ctx
        self.client = AIClient(ctx["settings"])
        self.lock = threading.Lock()
        self.fatal: Exception | None = None
        self.done = 0
        self.failed = 0
        self.total = len(ctx["entries"])
        self.review_pass = bool(ctx["settings"].get("review_pass", True))

    # ------------------------------------------------------------ utils
    def log(self, msg: str, level: str = "info") -> None:
        self.ctx["log"](msg, level)

    def cancelled(self) -> bool:
        return self.ctx["cancel"].is_set()

    def _bump(self, entries: list, ok: bool) -> None:
        with self.lock:
            if ok:
                self.done += len(entries)
            else:
                self.failed += len(entries)
            self.ctx["progress"](self.done, self.total, self.failed)

    def _save(self) -> None:
        try:
            self.ctx["save"]()
        except Exception:
            pass

    # ------------------------------------------------------------ glossaries
    def build_auto_terms(self) -> list[dict]:
        if not self.ctx["settings"].get("auto_glossary", True) or not self.ctx["entries"]:
            return []
        sample, size = [], 0
        for e in self.ctx["entries"]:
            if e.status != "pending":
                continue
            line = f"- {e.src}"
            if size + len(line) > 5000:
                break
            sample.append(line)
            size += len(line)
        if len(sample) < 6:
            return []
        try:
            self.log("正在提取专有名词，生成项目术语表…")
            content = self.client.chat(
                [
                    {"role": "system", "content": AUTO_TERM_PROMPT},
                    {"role": "user", "content": "\n".join(sample)},
                ],
                json_mode=True,
                max_tokens=1200,
            )
            data = extract_json(content)
            terms = data.get("terms") if isinstance(data, dict) else data
            out, seen = [], set()
            for t in terms or []:
                if not isinstance(t, dict):
                    continue
                en, zh = str(t.get("en", "")).strip(), str(t.get("zh", "")).strip()
                if en and zh and en.lower() not in seen:
                    seen.add(en.lower())
                    out.append({"en": en, "zh": zh, "note": "AI 提取"})
            self.log(f"术语提取完成：{len(out)} 条", "ok")
            return out
        except Exception as exc:
            self.log(f"术语提取失败（不影响翻译）：{exc}", "warn")
            return []

    def _glossary_for(self, batch) -> dict:
        text = "\n".join(e.src for e in batch).lower()
        out = {}
        for t in self.ctx["glossary"]:
            en = t.get("en", "")
            if not en:
                continue
            if en.lower() in text:
                out[en] = t.get("zh", "")
        return dict(list(out.items())[:80])

    # ------------------------------------------------------------ batching
    def make_batches(self, entries: list) -> list[list]:
        budget = int(self.ctx["settings"].get("batch_chars", 2400) or 2400)
        max_items = 45
        batches, cur, size = [], [], 0
        for e in entries:
            n = len(e.src) + 60
            if cur and (size + n > budget or len(cur) >= max_items):
                batches.append(cur)
                cur, size = [], 0
            cur.append(e)
            size += n
        if cur:
            batches.append(cur)
        return batches

    # ------------------------------------------------------------ prompts
    def _lang(self) -> tuple[str, str]:
        code = self.ctx["settings"].get("target_lang", "zh_CN")
        return TARGET_NAME.get(code, "简体中文"), LANG_STYLE.get(code, LANG_STYLE["zh_CN"])

    def _system_text(self) -> str:
        label, style = self._lang()
        system = SYSTEM_PROMPT + f"\n\n本次目标语言：{label}。{style}"
        extra = (self.ctx["settings"].get("extra_prompt") or "").strip()
        if extra:
            system += "\n\n项目附加要求（优先级高于通用风格，但不得违反占位符规则）：\n" + extra
        return system

    def _messages(self, batch, strict_note: str = "") -> list[dict]:
        entries = []
        for e in batch:
            masked, _ = mask_placeholders(e.src)
            entries.append({
                "id": e.id,
                "text": masked,
                "file": _short_path(self.ctx["files"].get(e.fid, "")),
            })
        label, _ = self._lang()
        payload = {
            "task": "translate",
            "project": self.ctx["name"],
            "platform": "Minecraft " + ("Java 版" if self.ctx["edition"] == "java" else "基岩版"),
            "content_type": self.ctx["kind"],
            "target_language": label,
            "glossary": self._glossary_for(batch),
            "entries": entries,
        }
        user = "请翻译下列条目，逐条返回，不得遗漏。\n" + _dumps(payload)
        if strict_note:
            user += "\n\n注意：" + strict_note
        return [
            {"role": "system", "content": self._system_text()},
            {"role": "user", "content": user},
        ]

    # ------------------------------------------------------------ core
    def _call(self, batch, strict_note: str = "") -> dict[str, str]:
        last: Exception | None = None
        for attempt in range(2):
            if self.cancelled():
                raise AIError("已停止")
            try:
                content = self.client.chat(self._messages(batch, strict_note), json_mode=True)
                data = extract_json(content)
                mapping = normalize_translations(data)
                if mapping:
                    return mapping
                raise AIError("模型没有返回任何译文")
            except AIError as exc:
                last = exc
                if exc.status in (401, 403) or self.cancelled():
                    raise
                if attempt == 0:
                    # 可被「停止」打断的等待
                    self.ctx["cancel"].wait(1.5)
                    continue
                raise
        raise last or AIError("翻译失败")

    def _validate(self, entry, raw: str | None) -> tuple[str | None, str]:
        """校验模型返回的「遮罩后」译文（翻译阶段：占位符已换成 [[#n#]]）。"""
        if raw is None:
            return None, "模型遗漏该条"
        if not isinstance(raw, str) or not raw.strip():
            return None, "译文为空"
        masked_src, tokens = mask_placeholders(entry.src)
        expected = re.findall(r"\[\[#(\d+)#\]\]", masked_src)
        got = re.findall(r"\[\[#(\d+)#\]\]", raw)
        if sorted(expected) != sorted(got):
            return None, "占位符缺失或重复"
        text, missing = unmask_placeholders(raw, tokens)
        if missing or ("[[" in text and "[[" not in entry.src):
            return None, "占位符异常"
        return self._restore_spacing(entry, text), ""

    def _restore_spacing(self, entry, text: str) -> str:
        """保留原文首尾空白/换行；原文本身没有首尾空白则清掉模型加的空格。"""
        if entry.src == entry.src.strip():
            return text.strip()
        lead = entry.src[: len(entry.src) - len(entry.src.lstrip())]
        trail = entry.src[len(entry.src.rstrip()):]
        return lead + text.strip() + trail

    def _validate_plain(self, entry, raw: str | None) -> tuple[str | None, str]:
        """校验未遮罩的普通译文（审校阶段模型看到的是原文占位符本身）。"""
        if raw is None:
            return None, "模型遗漏该条"
        if not isinstance(raw, str) or not raw.strip():
            return None, "译文为空"
        if sorted(placeholder_signature(entry.src)) != sorted(placeholder_signature(raw)):
            return None, "占位符缺失或重复"
        if "[[" in raw and "[[" not in entry.src:
            return None, "占位符异常"
        return self._restore_spacing(entry, raw), ""

    def _review(self, batch) -> None:
        items: list[dict] = []
        masks: dict[str, list[str]] = {}
        for e in batch:
            if not e.dst:
                continue
            masked_src, _ = mask_placeholders(e.src)
            masked_dst, dst_tokens = mask_placeholders(e.dst)
            masks[e.id] = dst_tokens
            items.append({"id": e.id, "source": masked_src, "translation": masked_dst})
        if not items:
            return
        try:
            label, style = self._lang()
            content = self.client.chat(
                [
                    {"role": "system", "content": REVIEW_PROMPT + f"\n本次目标语言：{label}。{style}"},
                    {"role": "user", "content": _dumps({"target_language": label, "entries": items})},
                ],
                json_mode=True,
            )
            mapping = normalize_translations(extract_json(content))
            for e in batch:
                refined = mapping.get(e.id)
                if not refined or not isinstance(refined, str):
                    continue
                tokens = masks.get(e.id, [])
                # 审校返回的占位符标记必须与送审时完全一致（同一个不落、不多出）
                got = re.findall(r"\[\[#(\d+)#\]\]", refined)
                if sorted(got) != sorted(str(i) for i in range(len(tokens))):
                    continue
                plain, missing = unmask_placeholders(refined, tokens)
                if missing:
                    continue
                text, reason = self._validate_plain(e, plain)
                if text and text.strip():
                    e.dst = text
        except Exception as exc:
            self.log(f"审校跳过（{exc}）", "warn")

    def _translate_chunk(self, batch: list, strict_note: str = "", depth: int = 0) -> None:
        if self.cancelled() or not batch:
            return
        try:
            mapping = self._call(batch, strict_note)
        except AIError as exc:
            if exc.status in (401, 403):
                self.fatal = exc
                raise
            msg = str(exc)
            if len(batch) > 1 and depth < 3 and (
                "JSON" in msg or "为空" in msg or "未返回" in msg
                or "没有返回" in msg or "没有任何译文" in msg
                or "截断" in msg
            ):
                mid = max(1, len(batch) // 2)
                self._translate_chunk(batch[:mid], strict_note, depth + 1)
                self._translate_chunk(batch[mid:], strict_note, depth + 1)
                return
            for e in batch:
                e.status = "failed"
                e.note = msg[:180]
            self._bump(batch, False)
            self.log(f"批次失败：{msg[:160]}", "error")
            self._save()
            return

        good, bad = [], []
        for e in batch:
            text, reason = self._validate(e, mapping.get(e.id))
            if text is None:
                e.note = reason
                bad.append(e)
            else:
                e.dst = text
                good.append(e)

        # 对漏译/占位符异常再给一次机会
        retry = list(bad)
        if retry:
            self.ctx["cancel"].wait(0.3)
            mapping2: dict = {}
            if not self.cancelled():
                try:
                    mapping2 = self._call(
                        retry,
                        "上一轮这些条目被遗漏或占位符不正确，请逐条补全；[[#n#]] 必须原样保留。",
                    )
                except AIError as exc:
                    if exc.status in (401, 403):
                        self.fatal = exc
                        raise
                    self.log(f"补译失败：{str(exc)[:120]}", "warn")
            still_bad = []
            for e in retry:
                text, reason = self._validate(e, mapping2.get(e.id))
                if text is None:
                    e.note = reason
                    still_bad.append(e)
                else:
                    e.dst = text
                    good.append(e)

            # 补译后仍失败的：长文本逐条再试一次
            final_bad = []
            for e in still_bad:
                if len(e.src) > 40 and not self.cancelled():
                    try:
                        mapping3 = self._call([e], "只翻译这一条，必须完整返回译文。")
                        text, reason = self._validate(e, mapping3.get(e.id))
                        if text is not None:
                            e.dst = text
                            good.append(e)
                            continue
                    except AIError as exc:
                        if exc.status in (401, 403):
                            self.fatal = exc
                            raise
                    except Exception:
                        pass
                e.status = "failed"
                final_bad.append(e)
            self._bump(final_bad, False)

        # 未翻译检查：英文原文被原样返回 → 再要求一次
        untouched = [e for e in good if is_unchanged(e.src, e.dst) and looks_english(e.src) and len(e.src) > 3]
        untouched = [e for e in untouched if e.status == "pending"]
        if untouched and not self.cancelled():
            try:
                mapping4 = self._call(
                    untouched,
                    "以下条目仍是英文原文。除资源 ID/命令外，必须译成中文；不要保留英文句子。",
                )
                for e in untouched:
                    text, reason = self._validate(e, mapping4.get(e.id))
                    if text is not None and not is_unchanged(e.src, text):
                        e.dst = text
            except AIError as exc:
                if exc.status in (401, 403):
                    self.fatal = exc
                    raise
            except Exception:
                pass

        for e in good:
            e.status = "done"
            if is_unchanged(e.src, e.dst):
                e.note = e.note or "与原文相同"

        if self.review_pass and good and not self.cancelled():
            self._review(good)
            for e in good:
                e.note = "" if not is_unchanged(e.src, e.dst) else (e.note or "与原文相同")

        self._bump(good, True)
        self._save()

    # ------------------------------------------------------------ run
    def run(self) -> None:
        pending = [e for e in self.ctx["entries"] if e.status in ("pending", "failed")]
        self.total = len(pending)
        self.ctx["progress"](0, self.total, 0)
        if not pending:
            self.log("没有待翻译条目", "warn")
            return

        auto = self.build_auto_terms()
        if auto:
            self.ctx["auto_terms"] = auto
            merged = {t["en"].lower(): t for t in self.ctx["glossary"]}
            for t in auto:
                merged.setdefault(t["en"].lower(), t)
            self.ctx["glossary"] = list(merged.values())
            self._save()

        batches = self.make_batches(pending)
        workers = max(1, min(int(self.ctx["settings"].get("concurrency", 3) or 3), 8))
        self.log(
            f"开始翻译：{len(pending)} 条 / {len(batches)} 批，并发 {workers}，"
            f"模型 {self.ctx['settings'].get('model')}，审校{'开启' if self.review_pass else '关闭'}"
        )
        t0 = time.time()
        try:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(self._translate_chunk, b): b for b in batches}
                for fut in as_completed(futures):
                    if self.cancelled():
                        break
                    batch = futures.get(fut) or []
                    try:
                        fut.result()
                    except AIError as exc:
                        if exc.status in (401, 403):
                            self.fatal = exc
                            break
                        self.log(f"批次异常：{exc}", "error")
                        self._mark_batch_error(batch, str(exc))
                    except Exception as exc:
                        self.log(f"批次异常：{exc}", "error")
                        self._mark_batch_error(batch, str(exc))
        finally:
            if self.fatal:
                self.log(f"翻译中止：{self.fatal}", "error")
            self._save()
            elapsed = int(time.time() - t0)
            self.log(f"翻译结束：成功 {self.done} 条，失败 {self.failed} 条，用时 {elapsed}s", "ok")

    def _mark_batch_error(self, batch: list, msg: str) -> None:
        """批次因意外异常中断时，把还没定稿的条目落到 failed，别让它们悄悄停在待翻译。"""
        touched = False
        for e in batch:
            if e.status != "pending":
                continue
            if e.dst:
                e.status = "done"
            else:
                e.status = "failed"
                e.note = msg[:180]
            touched = True
        if touched:
            self._save()


def _dumps(obj) -> str:
    import json
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
