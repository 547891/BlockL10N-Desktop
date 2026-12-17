"""规划模式（Plan Mode）：先把玩法拆成「设计备注 + 可调功能卡片 + 蓝图」，再交给生成器写代码。

这里只负责和模型对话、把模型输出收敛成稳定结构；真正落盘与构建由 creator 负责。
"""
from __future__ import annotations

import json
import re
import time

from .ai import AIClient, AIError, extract_json

NOTE_KINDS = ("视觉", "手感", "机制", "反馈", "平衡")
FIELD_TYPES = ("switch", "choice", "number", "text")

KIND_HINT = {
    "java_mod": "Java 模组（Fabric 优先纯数据实现：fabric.mod.json + data/ 函数/进度/配方，产物可直接打包 .jar，需安装 Fabric API；需要注册新物品方块时才写 Java 工程）",
    "java_resourcepack": "Java 资源包：偏贴图、模型、界面、音效",
    "java_datapack": "Java 数据包：偏函数、进度、配方、战利品表",
    "bedrock_resourcepack": "基岩版资源包：偏贴图、UI、语言",
    "bedrock_behaviorpack": "基岩版行为包：偏实体、物品、方块、配方、函数",
    "bedrock_addon": "基岩版附加包：资源包 + 行为包，偏完整玩法",
}

PLAN_SYSTEM = """你是 Minecraft 模组设计助手「Steve」。用户会用一句话描述想做的内容，你把它拆成一份可落地、可调参的设计方案。
只输出 JSON，不要 Markdown，不要解释。

输出结构：
{
  "reply": "回应+追问+说明你改了什么，1-3 句中文，口语一点",
  "notes": [{"kind": "机制", "text": "一句话设计备注"}],
  "features": [
    {
      "name": "功能名（中文，4-12 字）",
      "desc": "这个功能做什么，一句话",
      "fields": [
        {"key": "interval_ticks", "label": "输出间隔", "type": "choice",
         "value": "10秒 (200 ticks)", "options": ["5秒 (100 ticks)", "10秒 (200 ticks)", "30秒 (600 ticks)"],
         "note": "游戏刻，20 tick = 1 秒"},
        {"key": "enabled", "label": "是否启用", "type": "switch", "value": "on"},
        {"key": "output_text", "label": "输出内容", "type": "text", "value": "你好，世界"},
        {"key": "radius", "label": "作用半径", "type": "number", "value": "4", "unit": "格"}
      ]
    }
  ],
  "blueprint": {"mod_id": "英文小写下划线 id", "mod_name": "中文名", "version": "1.0.0", "summary": "整包一句话说明"},
  "requires": [{"name": "Create", "id": "create", "source": "Modrinth"}]
}

硬性规则：
1. notes 给 4-6 条，kind 只能是：视觉、手感、机制、反馈、平衡。每条一句话，具体到能指导写代码，不要空话。
2. features 给 1-3 个，每个 3-6 个字段。字段是玩家真正能调的参数，不是装饰。
3. 字段 type 只能是 switch / choice / number / text：
   - switch 的 value 只能是 "on" 或 "off"
   - choice 必须给 options，2-6 个，value 必须等于其中一个 option
   - number 的 value 是数字字符串，可给 unit
   - text 的 value 是字符串
4. key 用英文小写下划线，全项目唯一；label 用中文，6 字以内。
5. 用户没要求改的字段，保持「当前规划」里的原值，不要自作主张改掉用户调过的参数。
6. 如果用户描述太模糊，就按最合理的默认值先做一版，并在 reply 里说明你的假设，同时追问一个关键问题。
7. 不要输出代码，不要输出文件，只输出上面的规划。
8. mod_id 只能用 a-z0-9_，2-32 位；version 用 x.y.z。"""


def _now() -> int:
    return int(time.time())


def _clean_text(v, limit: int = 160) -> str:
    s = re.sub(r"\s+", " ", str(v or "")).strip()
    return s[:limit]


def _slug(v, fallback: str = "mod") -> str:
    s = re.sub(r"[^a-z0-9_]+", "_", str(v or "").lower()).strip("_")
    s = re.sub(r"_{2,}", "_", s)
    return (s or fallback)[:32]


def _field_key(label: str, idx: int) -> str:
    # 中文 label 没有可读的英文键时，用稳定序号键，避免每次对话都变
    return f"field_{idx + 1}"


def normalize_field(raw: dict, idx: int, prev: dict | None = None) -> dict | None:
    if not isinstance(raw, dict):
        return None
    label = _clean_text(raw.get("label") or raw.get("name"), 24)
    if not label:
        return None
    ftype = str(raw.get("type") or "").strip().lower()
    if ftype not in FIELD_TYPES:
        ftype = "text"
    key = _clean_text(raw.get("key"), 40)
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", key or ""):
        key = (prev or {}).get("key") or _field_key(label, idx)
    value = raw.get("value")
    options: list[str] = []

    if ftype == "switch":
        if isinstance(value, bool):
            value = "on" if value else "off"
        value = "on" if str(value).lower() in {"on", "true", "1", "yes", "开", "启用"} else "off"
    elif ftype == "choice":
        opts = raw.get("options")
        if isinstance(opts, dict):
            opts = list(opts.keys())
        if isinstance(opts, list):
            options = [_clean_text(o, 40) for o in opts if _clean_text(o, 40)][:6]
        if len(options) < 2:
            ftype = "text"
        else:
            value = _clean_text(value, 40)
            if value not in options:
                value = options[0]
    elif ftype == "number":
        try:
            num = float(str(value).strip())
            value = str(int(num)) if num == int(num) else str(num)
        except Exception:
            m = re.search(r"-?\d+(?:\.\d+)?", str(value))
            value = m.group(0) if m else "0"
    else:
        value = _clean_text(value, 200)

    out = {"key": key, "label": label, "type": ftype, "value": value}
    if options:
        out["options"] = options
    unit = _clean_text(raw.get("unit"), 8)
    if unit and ftype == "number":
        out["unit"] = unit
    note = _clean_text(raw.get("note"), 60)
    if note:
        out["note"] = note
    return out


def normalize_plan(data: dict, prev: dict | None = None, meta: dict | None = None,
                   strict: bool = False) -> dict:
    """把模型输出收敛成稳定结构；不合法就抛 AIError。

    strict=True 用于保存界面上手工改过的规划：用户清空的列表要真的清空，
    不能像 AI 输出那样回退到上一次的内容。
    """
    if not isinstance(data, dict):
        raise AIError("规划结果不是 JSON 对象")
    prev = prev or {}
    meta = meta or {}

    reply = _clean_text(data.get("reply") or data.get("message"), 400)
    if not reply:
        reply = "已经按你的描述拆好了，右边可以逐项调，确认后我就开始写。"

    raw_notes = data.get("notes")
    notes: list[dict] = []
    if isinstance(raw_notes, list):
        for n in raw_notes[:40 if strict else 8]:
            if isinstance(n, str):
                kind, text = "机制", n
            elif isinstance(n, dict):
                kind = _clean_text(n.get("kind") or n.get("type"), 6)
                text = n.get("text") or n.get("content") or n.get("desc")
            else:
                continue
            kind = kind if kind in NOTE_KINDS else "机制"
            text = _clean_text(text, 120)
            if text:
                notes.append({"kind": kind, "text": text})
    if not notes and not (strict and isinstance(raw_notes, list)):
        notes = list(prev.get("notes") or [])
    if not notes and not strict:
        raise AIError("模型没有给出任何设计备注")

    prev_features = {str(f.get("name")): f for f in (prev.get("features") or []) if isinstance(f, dict)}
    raw_features = data.get("features")
    features: list[dict] = []
    if isinstance(raw_features, list):
        for i, f in enumerate(raw_features[:3]):
            if not isinstance(f, dict):
                continue
            name = _clean_text(f.get("name") or f.get("title"), 24)
            if not name:
                continue
            old = prev_features.get(name) or {}
            old_fields = old.get("fields") or []
            fields: list[dict] = []
            raw_fields = f.get("fields") or f.get("params") or []
            if isinstance(raw_fields, dict):
                raw_fields = [{"label": k, "value": v} for k, v in raw_fields.items()]
            for j, rf in enumerate((raw_fields or [])[:6]):
                prev_field = old_fields[j] if j < len(old_fields) else None
                nf = normalize_field(rf, j, prev_field)
                if nf:
                    fields.append(nf)
            if not fields:
                continue
            features.append({
                "id": old.get("id") or f"f{i + 1}",
                "name": name,
                "desc": _clean_text(f.get("desc") or f.get("summary"), 120),
                "fields": fields,
            })
    if not features and not (strict and isinstance(raw_features, list)):
        features = list(prev.get("features") or [])
    if not features and not strict:
        raise AIError("模型没有给出任何可调功能卡片，请换更强的模型或再描述具体一点")

    bp_raw = data.get("blueprint") if isinstance(data.get("blueprint"), dict) else {}
    prev_bp = prev.get("blueprint") or {}
    bp = {
        "mod_id": _slug(bp_raw.get("mod_id") or bp_raw.get("id") or prev_bp.get("mod_id"), "custom_mod"),
        "mod_name": _clean_text(bp_raw.get("mod_name") or bp_raw.get("name") or prev_bp.get("mod_name")
                                or meta.get("name"), 40),
        "version": _clean_text(bp_raw.get("version") or prev_bp.get("version") or "1.0.0", 16),
        "summary": _clean_text(bp_raw.get("summary") or data.get("reply") or prev_bp.get("summary"), 200),
    }
    if not re.fullmatch(r"\d+\.\d+\.\d+", bp["version"]):
        bp["version"] = "1.0.0"
    if not bp["mod_name"]:
        bp["mod_name"] = _clean_text(meta.get("name"), 40) or "未命名"

    requires: list[dict] = []
    raw_req = data.get("requires")
    if isinstance(raw_req, list):
        for r in raw_req[:20 if strict else 4]:
            if isinstance(r, str):
                requires.append({"name": r, "id": _slug(r), "source": "Modrinth"})
            elif isinstance(r, dict):
                nm = _clean_text(r.get("name"), 40)
                if not nm:
                    continue
                requires.append({
                    "name": nm,
                    "id": _slug(r.get("id") or nm),
                    "source": _clean_text(r.get("source") or "Modrinth", 20),
                })
    if not requires and not (strict and isinstance(raw_req, list)):
        requires = list(prev.get("requires") or [])

    return {
        "reply": reply,
        "notes": notes,
        "features": features,
        "blueprint": bp,
        "requires": requires,
    }


def plan_to_spec(plan: dict, meta: dict) -> str:
    """把规划转成给生成器看的规格文本。"""
    lines: list[str] = []
    bp = plan.get("blueprint") or {}
    if bp.get("mod_name") or bp.get("mod_id"):
        lines.append(f"工程名：{bp.get('mod_name', '')}（id: {bp.get('mod_id', '')}，版本 {bp.get('version', '1.0.0')}）")
    req = plan.get("requires") or []
    if req:
        lines.append("前置依赖：" + "、".join(f"{r.get('name')}（{r.get('id')}，来源 {r.get('source')}）" for r in req))
        lines.append("以上前置必须写进依赖声明，并在代码里只调用它们公开的 API；版本要匹配。")

    lines.append("功能规格：")
    for i, f in enumerate(plan.get("features") or [], 1):
        lines.append(f"{i}. {f.get('name')}：{f.get('desc') or ''}")
        for fd in f.get("fields") or []:
            label = fd.get("label") or fd.get("key")
            val = fd.get("value")
            if fd.get("type") == "switch":
                val = "开启" if val == "on" else "关闭"
            unit = fd.get("unit") or ""
            note = f"（{fd['note']}）" if fd.get("note") else ""
            lines.append(f"   - {label}：{val}{unit}，配置键 {fd.get('key')}{note}")
    notes = plan.get("notes") or []
    if notes:
        lines.append("设计备注：")
        for n in notes:
            lines.append(f"- [{n.get('kind')}] {n.get('text')}")
    lines.append("以上参数必须是可配置的（配置文件或游戏内设置界面），默认值就是上面写的值。")
    return "\n".join(lines)


def generate(cfg: dict, meta: dict, plan: dict | None, user_text: str, history: list[dict],
             materials: list[dict] | None = None) -> dict:
    """跑一次规划对话，返回 normalize 后的规划（含 reply）。"""
    client = AIClient(cfg)
    kind = meta.get("kind", "java_mod")
    ctx = {
        "目标类型": KIND_HINT.get(kind, "Minecraft 内容"),
        "Minecraft 版本": meta.get("mc_version"),
        "加载器/格式": meta.get("framework") if kind == "java_mod" else meta.get("pack_format"),
        "项目名": meta.get("name"),
        "原始需求": meta.get("prompt"),
    }
    parts = ["项目信息：", json.dumps(ctx, ensure_ascii=False, indent=1)]
    if materials:
        mats = [{"文件名": m.get("name"), "类型": m.get("kind"), "字节": m.get("size")}
                for m in materials[:20]]
        parts += ["", "用户上传的项目素材（规划功能时如果有贴图/音效/模型需求，请优先说明用这些素材；"
                  "不要在规划里要求重新生成同用途的贴图）：",
                  json.dumps(mats, ensure_ascii=False, indent=1)]
    if plan:
        slim = {
            "notes": plan.get("notes"),
            "features": plan.get("features"),
            "blueprint": plan.get("blueprint"),
            "requires": plan.get("requires"),
        }
        parts += ["", "当前规划（字段 value 是用户现在选定的值，务必沿用）：",
                  json.dumps(slim, ensure_ascii=False, indent=1)]
    if history:
        dialog = "\n".join(f"{'用户' if m.get('role') == 'user' else 'Steve'}：{m.get('text')}"
                           for m in history[-12:])
        parts += ["", "最近的对话：", dialog]
    parts += ["", f"用户这次说：{user_text}", "", "请输出更新后的完整规划 JSON。"]

    content = client.chat(
        [
            {"role": "system", "content": PLAN_SYSTEM},
            {"role": "user", "content": "\n".join(parts)},
        ],
        json_mode=True,
        max_tokens=min(int(cfg.get("max_tokens", 8192) or 8192), 8000),
    )
    data = extract_json(content)
    return normalize_plan(data, plan, meta)
