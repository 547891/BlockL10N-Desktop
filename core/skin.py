"""AI 皮肤工坊：AI 逐像素作画 + 手工编辑。

工作方式：
模型给出调色板，并把底层六个部位（头、身、左右臂、左右腿）与外层六块
（帽子、外套、左右袖、左右裤腿）的每个面逐字符画出来，一个字符就是一个像素。
本模块只做三件事——校验尺寸、按官方 UV 坐标拼接、把外层按 alpha 叠在底层上。
没有任何模板参与成像：脸的形状、发型、衣服褶皱、阴影、外层装饰，全部由模型决定。

只返回配色配方、不返回画布的结果会被拒绝并重画，不会用程序代画。
"""
from __future__ import annotations

import base64
import copy
import io
import json
import re
import threading
import traceback
from pathlib import Path

from PIL import Image

from .ai import AIClient, AIError, extract_json
from .pixels import parse_color
from .config import get_settings
from .util import DATA_DIR, new_id, now_ts, read_json, write_json

SKINS_DIR = DATA_DIR / "skins"
SIZE = 64

# ---------------------------------------------------------------- UV 布局
# 每个部位 6 个面；值为 (x, y, w, h)，对应 64×64 皮肤上的像素区域。
HEAD = {
    "top": (8, 0, 8, 8),
    "bottom": (16, 0, 8, 8),
    "right": (0, 8, 8, 8),
    "front": (8, 8, 8, 8),
    "left": (16, 8, 8, 8),
    "back": (24, 8, 8, 8),
}
BODY = {
    "top": (20, 16, 8, 4),
    "bottom": (28, 16, 8, 4),
    "right": (16, 20, 4, 12),
    "front": (20, 20, 8, 12),
    "left": (28, 20, 4, 12),
    "back": (32, 20, 8, 12),
}
ARM_R = {
    "top": (44, 16, 4, 4),
    "bottom": (48, 16, 4, 4),
    "right": (40, 20, 4, 12),
    "front": (44, 20, 4, 12),
    "left": (48, 20, 4, 12),
    "back": (52, 20, 4, 12),
}
ARM_L = {
    "top": (36, 48, 4, 4),
    "bottom": (40, 48, 4, 4),
    "right": (32, 52, 4, 12),
    "front": (36, 52, 4, 12),
    "left": (40, 52, 4, 12),
    "back": (44, 52, 4, 12),
}
LEG_R = {
    "top": (4, 16, 4, 4),
    "bottom": (8, 16, 4, 4),
    "right": (0, 20, 4, 12),
    "front": (4, 20, 4, 12),
    "left": (8, 20, 4, 12),
    "back": (12, 20, 4, 12),
}
LEG_L = {
    "top": (20, 48, 4, 4),
    "bottom": (24, 48, 4, 4),
    "right": (16, 52, 4, 12),
    "front": (20, 52, 4, 12),
    "left": (24, 52, 4, 12),
    "back": (28, 52, 4, 12),
}

# 六个部位 → 展开图坐标，用于把模型画的每个面贴回 64×64 画布
SKIN_LAYOUT = {
    "head": HEAD,
    "body": BODY,
    "right_arm": ARM_R,
    "left_arm": ARM_L,
    "right_leg": LEG_R,
    "left_leg": LEG_L,
}
# 第二层（overlay）：帽子、外套、袖口、裤腿，坐标同样是官方 64×64 布局
HAT = {
    "top": (40, 0, 8, 8), "bottom": (48, 0, 8, 8),
    "right": (32, 8, 8, 8), "front": (40, 8, 8, 8),
    "left": (48, 8, 8, 8), "back": (56, 8, 8, 8),
}
JACKET = {
    "top": (20, 32, 8, 4), "bottom": (28, 32, 8, 4),
    "right": (16, 36, 4, 12), "front": (20, 36, 8, 12),
    "left": (28, 36, 4, 12), "back": (32, 36, 8, 12),
}
SLEEVE_R = {
    "top": (44, 32, 4, 4), "bottom": (48, 32, 4, 4),
    "right": (40, 36, 4, 12), "front": (44, 36, 4, 12),
    "left": (48, 36, 4, 12), "back": (52, 36, 4, 12),
}
SLEEVE_L = {
    "top": (52, 48, 4, 4), "bottom": (56, 48, 4, 4),
    "right": (48, 52, 4, 12), "front": (52, 52, 4, 12),
    "left": (56, 52, 4, 12), "back": (60, 52, 4, 12),
}
PANT_R = {
    "top": (4, 32, 4, 4), "bottom": (8, 32, 4, 4),
    "right": (0, 36, 4, 12), "front": (4, 36, 4, 12),
    "left": (8, 36, 4, 12), "back": (12, 36, 4, 12),
}
PANT_L = {
    "top": (4, 48, 4, 4), "bottom": (8, 48, 4, 4),
    "right": (0, 52, 4, 12), "front": (4, 52, 4, 12),
    "left": (8, 52, 4, 12), "back": (12, 52, 4, 12),
}
OVERLAY_LAYOUT = {
    "hat": HAT,
    "jacket": JACKET,
    "right_sleeve": SLEEVE_R,
    "left_sleeve": SLEEVE_L,
    "right_pant": PANT_R,
    "left_pant": PANT_L,
}
OVERLAY_SIZES = {
    "hat": (8, 8),
    "jacket": (8, 12),
    "right_sleeve": (4, 12),
    "left_sleeve": (4, 12),
    "right_pant": (4, 12),
    "left_pant": (4, 12),
}
OVERLAY_LABELS = {
    "hat": "帽子", "jacket": "外套",
    "right_sleeve": "右袖", "left_sleeve": "左袖",
    "right_pant": "右裤腿", "left_pant": "左裤腿",
}

PART_LABELS = {
    "head": "头", "body": "身体", "right_arm": "右臂",
    "left_arm": "左臂", "right_leg": "右腿", "left_leg": "左腿",
}
FACE_LABELS = {
    "front": "正面", "back": "背面", "left": "左面",
    "right": "右面", "top": "顶面", "bottom": "底面",
}
PART_SIZES = {
    "head": (8, 8),
    "body": (8, 12),
    "right_arm": (4, 12),
    "left_arm": (4, 12),
    "right_leg": (4, 12),
    "left_leg": (4, 12),
}


PART_ALIAS = {
    "head": "head", "头": "head", "头部": "head",
    "body": "body", "身体": "body", "躯干": "body",
    "right_arm": "right_arm", "右臂": "right_arm", "右手臂": "right_arm",
    "left_arm": "left_arm", "左臂": "left_arm", "左手臂": "left_arm",
    "right_leg": "right_leg", "右腿": "right_leg",
    "left_leg": "left_leg", "左腿": "left_leg",
    "hat": "hat", "帽子": "hat", "头饰": "hat",
    "jacket": "jacket", "外套": "jacket", "上衣外层": "jacket",
    "right_sleeve": "right_sleeve", "右袖": "right_sleeve", "右袖子": "right_sleeve",
    "left_sleeve": "left_sleeve", "左袖": "left_sleeve", "左袖子": "left_sleeve",
    "right_pant": "right_pant", "右裤腿": "right_pant", "右裤脚": "right_pant",
    "left_pant": "left_pant", "左裤腿": "left_pant", "左裤脚": "left_pant",
}
FACE_ALIAS = {
    "front": "front", "正面": "front", "前": "front", "前面": "front",
    "back": "back", "背面": "back", "后": "back", "后面": "back",
    "left": "left", "左面": "left", "左侧": "left",
    "right": "right", "右面": "right", "右侧": "right",
    "top": "top", "顶面": "top", "上面": "top", "顶部": "top",
    "bottom": "bottom", "底面": "bottom", "下面": "bottom", "底部": "bottom",
}


def _normalize_parts(raw: dict) -> dict:
    """模型常用中文键名，先统一成内部键名。"""
    out: dict[str, dict] = {}
    for key, block in raw.items():
        part = PART_ALIAS.get(str(key).strip().lower(), str(key).strip().lower())
        if not isinstance(block, dict):
            continue
        faces: dict[str, object] = {}
        for fkey, value in block.items():
            face = FACE_ALIAS.get(str(fkey).strip().lower(), str(fkey).strip().lower())
            faces[face] = value
        out[part] = faces
    return out


# 标准眼睛窗口：head.front 第 5、6 行第 3-6 列（1 起算），共 8 个像素。
# 只保护眼睛这一小块，不再把整张脸（第 4-8 行）都当成遮挡区，
# 否则帽子稍有刘海/鬓角就会被重画或挖空，正面看起来像缺了一块。
EYE_ZONE_ROWS = (4, 5)  # 0 起算的第 5、6 行
EYE_ZONE_COLS = (2, 3, 4, 5)  # 0 起算的第 3-6 列
EYE_ZONE_SLACK = 0  # 眼睛窗口内不允许被帽子盖住


def _hat_face_cover(hat_front: list[str]) -> int:
    """帽子正面在「标准眼睛窗口」里的不透明像素数（0-8）。"""
    if not hat_front:
        return 0
    n = 0
    for r in EYE_ZONE_ROWS:
        if r >= len(hat_front):
            continue
        row = hat_front[r] or ""
        for c in EYE_ZONE_COLS:
            if c < len(row) and row[c] not in ". ":
                n += 1
    return n


def _hat_eye_cover(hat_front: list[str]) -> int:
    """帽子正面在「标准眼睛窗口」里的不透明像素数（0-8），仅用于日志描述。"""
    return _hat_face_cover(hat_front)


def punch_hat_face(overlay: dict) -> int:
    """把帽子正面「标准眼睛窗口」的像素强制改成透明，让底层眼睛露出来。

    返回挖空的像素数。外层流程多版都改不好时用它兜底：
    只挖眼睛那一小块（最多 8 像素），帽子其余部分保留。
    """
    block = overlay.get("hat") if isinstance(overlay, dict) else None
    if not isinstance(block, dict):
        return 0
    rows = block.get("front")
    if isinstance(rows, str):
        rows = rows.splitlines()
    if not isinstance(rows, list) or not rows:
        return 0
    out = list(rows)
    changed = 0
    for r in EYE_ZONE_ROWS:
        if r >= len(out):
            continue
        line = out[r]
        if not isinstance(line, str):
            continue
        chars = list(line)
        for c in EYE_ZONE_COLS:
            if c < len(chars) and chars[c] not in ". ":
                chars[c] = "."
                changed += 1
        out[r] = "".join(chars)
    block["front"] = out
    return changed


def _heal_base_rows(rows: list[str], width: int, height: int,
                    palette: dict, fallback: str | None) -> list[str] | None:
    """把底层某个面里透明的像素用最近的已有颜色补齐，消除破洞。

    模型偶尔会少写一截行、写错字符或把头顶留成 "."，导致 3D 预览里
    头顶/身体缺一块。整面全透明时用同部位正面的主色填满；已有颜色的
    面则从边缘向内逐圈补齐，返回修正后的等宽行。
    """
    grid: list[list[str]] = []
    for y in range(height):
        line = str(rows[y]) if y < len(rows) and rows[y] is not None else ""
        line = line[:width].ljust(width, ".")
        grid.append([ch if (ch != "." and ch in palette) else "." for ch in line])
    has_color = any(ch != "." for row in grid for ch in row)
    if not has_color:
        if not fallback:
            return None
        return [fallback * width for _ in range(height)]
    holes = sum(1 for row in grid for ch in row if ch == ".")
    if not holes:
        return ["".join(row) for row in grid]
    changed = True
    while changed:
        changed = False
        nxt = [row[:] for row in grid]
        for y in range(height):
            for x in range(width):
                if grid[y][x] != ".":
                    continue
                for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    yy, xx = y + dy, x + dx
                    if 0 <= yy < height and 0 <= xx < width and grid[yy][xx] != ".":
                        nxt[y][x] = grid[yy][xx]
                        changed = True
                        break
        grid = nxt
    # 理论上不会剩下，但孤立空位再兜底一次
    left = fallback or next((ch for row in grid for ch in row if ch != "."), ".")
    return ["".join(ch if ch != "." else left for ch in row) for row in grid]


def build_from_parts(data: dict) -> tuple[Image.Image | None, dict, list[dict]]:
    """把模型画的底层 + 外层拼成一张 64×64 皮肤。

    返回 (图, 统计, 调色板)。图可能为 None——表示画得太空或残缺，不足以成为一张皮肤。
    """
    from .pixels import clean_rows, parse_palette, render_canvas

    palette = parse_palette(data.get("palette"))
    parts = data.get("parts")
    if not palette:
        return None, {"reason": "调色板为空或格式不对"}, []
    if not isinstance(parts, dict):
        return None, {"reason": "没有 parts 画布"}, []
    parts = _normalize_parts(parts)

    overlay_raw = data.get("overlay") or data.get("outer") or {}
    overlay = _normalize_parts(overlay_raw) if isinstance(overlay_raw, dict) else {}

    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    missing: list[str] = []
    main_missing: list[str] = []
    unknown: set[str] = set()
    flat: list[str] = []
    overlay_missing: list[str] = []
    painted = 0
    short_rows = 0
    drawn_faces = 0
    overlay_faces = 0
    overlay_painted = 0

    def rows_of(src: dict, part: str, face: str) -> list[str]:
        block = src.get(part)
        if not isinstance(block, dict):
            return []
        return clean_rows(block.get(face))

    def check_flat(label: str, rows: list[str], w: int, h: int) -> None:
        if w * h < 48:  # 顶面/底面本来就小，不参与「太素」判定
            return
        chars = {ch for ch in "".join(rows) if ch in palette and ch != "."}
        need = 4 if label == "头正面" else 3
        if len(chars) < need:
            flat.append(f"{label}({len(chars)}色)")

    # ---- 底层：六个部位，一个面都不能少
    for part, layout in SKIN_LAYOUT.items():
        front = rows_of(parts, part, "front")
        if not front:
            main_missing.append(PART_LABELS[part])
        fallback = None
        if front:
            counts: dict[str, int] = {}
            for ch in "".join(front):
                if ch in palette:
                    counts[ch] = counts.get(ch, 0) + 1
            if counts:
                fallback = palette[max(counts, key=counts.get)]

        # 整面全透明时用来兜底的颜色键：优先取正面出现最多的字符
        fallback_ch: str | None = None
        if fallback:
            for block_faces in (parts.get(part) or {}).values():
                if not isinstance(block_faces, (list, str)):
                    continue
                flat_text = "".join(block_faces) if isinstance(block_faces, list) else block_faces
                counts_ch: dict[str, int] = {}
                for ch in flat_text:
                    if ch in palette and ch != ".":
                        counts_ch[ch] = counts_ch.get(ch, 0) + 1
                if counts_ch:
                    fallback_ch = max(counts_ch, key=counts_ch.get)
                    break
        for face, (x, y, w, h) in layout.items():
            rows = front if face == "front" else rows_of(parts, part, face)
            face_fb = fallback_ch
            if part == "head" and face == "top":
                # 整个头顶都没画时，用后脑/左右面最上排的头发颜色补，而不是脸色
                top_counts: dict[str, int] = {}
                for side in ("back", "left", "right"):
                    srows = rows_of(parts, part, side)
                    if srows:
                        for ch in str(srows[0]):
                            if ch in palette and ch != ".":
                                top_counts[ch] = top_counts.get(ch, 0) + 1
                if top_counts:
                    face_fb = max(top_counts, key=top_counts.get)
            label = PART_LABELS[part] + FACE_LABELS[face]
            if not rows:
                missing.append(label)
                if fallback:
                    img.paste(Image.new("RGBA", (w, h), fallback), (x, y))
                continue
            sub, st = render_canvas(rows, w, h, palette)
            painted += st["painted"]
            short_rows += st["short_rows"]
            unknown.update(st["unknown"])
            check_flat(label, rows, w, h)
            # 底层不允许有透明破洞：短行、错字、遗漏的像素都按邻近色补齐
            healed = _heal_base_rows(rows, w, h, palette, face_fb)
            if healed is not None:
                sub, _ = render_canvas(healed, w, h, palette)
                parts[part][face] = healed
                if face == "front":
                    front = healed
            img.alpha_composite(sub, (x, y))
            drawn_faces += 1
        # 6 个面全部不存在时也检查过（上面的循环已逐面处理）

    # 把补齐后的底层写回调用方传入的 data["parts"]（同一字典对象），
    # 保存的配方与 PNG 保持一致，后续 AI 修改 / 手工编辑不会再看到破洞
    raw_parts = data.get("parts")
    if isinstance(raw_parts, dict):
        raw_parts.clear()
        raw_parts.update(parts)

    # ---- 外层：帽子/外套/袖口/裤腿，允许留空，但给了就要对齐
    for part, layout in OVERLAY_LAYOUT.items():
        block = overlay.get(part)
        if not isinstance(block, dict):
            overlay_missing.append(OVERLAY_LABELS[part])
            continue
        drew = False
        for face, (x, y, w, h) in layout.items():
            rows = rows_of(overlay, part, face)
            if not rows:
                continue
            sub, st = render_canvas(rows, w, h, palette)
            img.alpha_composite(sub, (x, y))
            overlay_faces += 1
            overlay_painted += st["painted"]
            short_rows += st["short_rows"]
            unknown.update(st["unknown"])
            drew = True
        if not drew:
            overlay_missing.append(OVERLAY_LABELS[part])

    stats = {
        "faces": drawn_faces,
        "missing": missing,
        "main_missing": main_missing,
        "unknown": sorted(unknown)[:8],
        "painted": painted,
        "short_rows": short_rows,
        "colors": len(palette),
        "flat": flat[:12],
        "overlay_faces": overlay_faces,
        "overlay_painted": overlay_painted,
        "overlay_missing": overlay_missing,
        "hat_eye_hidden": _hat_eye_cover(rows_of(overlay, "hat", "front")),
        "hat_face_cover": _hat_face_cover(rows_of(overlay, "hat", "front")),
        "layers": 2 if overlay_faces else 1,
    }
    stats["quality"] = max(
        0,
        min(100, 100 - len(flat) * 3 - max(0, 10 - len(palette)) * 3 + (6 if overlay_faces else 0)),
    )
    palette_list = [
        {"key": k, "hex": "#%02X%02X%02X" % (v[0], v[1], v[2])}
        for k, v in palette.items()
    ]
    # 底线：六个部位的正面必须全在，36 个底层一个都不能缺，否则重画
    if painted < 40:
        stats["reason"] = "几乎没画出内容"
        return None, stats, palette_list
    if main_missing:
        stats["reason"] = "主要部位没画：" + "、".join(main_missing)
        return None, stats, palette_list
    if drawn_faces < 36:
        stats["reason"] = f"底层只画了 {drawn_faces}/36 个面"
        return None, stats, palette_list
    return img, stats, palette_list


def describe_issues(stats: dict) -> str:
    bits = []
    if stats.get("main_missing"):
        bits.append("整个部位没画：" + "、".join(stats["main_missing"]))
    if stats.get("missing"):
        bits.append("缺了 " + "、".join(stats["missing"][:8]) + " 这些面")
    if stats.get("unknown"):
        bits.append("字符 " + " ".join(stats["unknown"]) + " 不在调色板里")
    if stats.get("short_rows"):
        bits.append(f"{stats['short_rows']} 行长度不够")
    if stats.get("empty_rows"):
        bits.append(f"{stats['empty_rows']} 行是空的")
    if stats.get("painted", 0) < 40:
        bits.append("整张图几乎是空的")
    if stats.get("flat"):
        bits.append("这些面太素、缺明暗：" + "、".join(stats["flat"][:8]))
    if stats.get("colors", 0) < 9:
        bits.append(f"调色板只有 {stats.get('colors', 0)} 色，至少要 10 色才能画出层次")
    if stats.get("overlay_missing") and stats.get("overlay_faces"):
        bits.append("外层缺了：" + "、".join(stats["overlay_missing"][:6]))
    if stats.get("hat_face_cover", 0) > EYE_ZONE_SLACK:
        bits.append(f"帽子正面盖住了眼睛（{stats.get('hat_face_cover')} 像素）")
    return "；".join(bits) or "画布不完整"


HAIR_STYLES = {"short", "long", "ponytail", "hood", "helmet", "bald"}
TOP_STYLES = {"plain", "jacket", "armor", "robe", "stripes"}
BOTTOM_STYLES = {"pants", "shorts", "skirt"}
FACES = {"calm", "smile", "serious", "fierce", "glow", "mask"}
ACCENTS = {"belt", "shoulders", "gloves", "scarf"}

DEFAULT_COLORS = {
    "skin": "#E0AC7E",
    "hair": "#3B2A1E",
    "top": "#3E7C59",
    "bottom": "#4A4038",
    "shoes": "#2E2822",
    "accent": "#D9B45B",
    "eye": "#3A6EA5",
    "mouth": "#8A5A48",
}

WHITE = (244, 244, 240, 255)


# ---------------------------------------------------------------- 颜色工具

# ---------------------------------------------------------------- 配方规范化

def normalize_recipe(data: dict | None, base: dict | None = None) -> dict:
    """把模型返回（或模板）收拾成一定能渲染的配方。"""
    data = data if isinstance(data, dict) else {}
    base = base if isinstance(base, dict) else {}
    merged = {**base, **data}

    colors = dict(DEFAULT_COLORS)
    src_colors = merged.get("colors")
    if isinstance(src_colors, dict):
        for key in DEFAULT_COLORS:
            value = src_colors.get(key)
            if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value.strip()):
                colors[key] = value.strip().lower()

    hair = str(merged.get("hair", "short")).lower()
    top_style = str(merged.get("top_style", "plain")).lower()
    bottom_style = str(merged.get("bottom_style", "pants")).lower()
    face = str(merged.get("face", "calm")).lower()

    parts = merged.get("accent_parts")
    if isinstance(parts, str):
        parts = [parts]
    if not isinstance(parts, list):
        parts = []
    accents = [p for p in (str(x).lower() for x in parts) if p in ACCENTS]

    try:
        shoes = int(merged.get("shoes", 2))
    except (TypeError, ValueError):
        shoes = 2
    shoes = max(1, min(3, shoes))

    name = str(merged.get("name") or "").strip()[:24]
    details = str(merged.get("details") or "").strip()[:120]

    return {
        "name": name,
        "colors": colors,
        "hair": hair if hair in HAIR_STYLES else "short",
        "top_style": top_style if top_style in TOP_STYLES else "plain",
        "bottom_style": bottom_style if bottom_style in BOTTOM_STYLES else "pants",
        "shoes": shoes,
        "accent_parts": accents,
        "face": face if face in FACES else "calm",
        "details": details,
    }


# ---------------------------------------------------------------- 模板

TEMPLATES = [
    {
        "id": "adventurer",
        "name": "经典冒险者",
        "tag": "冒险",
        "recipe": {
            "name": "经典冒险者",
            "colors": {"skin": "#E0AC7E", "hair": "#3B2A1E", "top": "#3E7C59", "bottom": "#4A4038",
                       "shoes": "#2E2822", "accent": "#D9B45B", "eye": "#3A6EA5", "mouth": "#8A5A48"},
            "hair": "short", "top_style": "jacket", "bottom_style": "pants",
            "shoes": 2, "accent_parts": ["belt"], "face": "calm",
            "details": "绿上衣、深色长裤，腰上一条旧皮带。",
        },
    },
    {
        "id": "frost_knight",
        "name": "霜铸骑士",
        "tag": "重甲",
        "recipe": {
            "name": "霜铸骑士",
            "colors": {"skin": "#D9C6B4", "hair": "#C9D6E4", "top": "#4A6E8C", "bottom": "#37485C",
                       "shoes": "#232C38", "accent": "#9BD7EE", "eye": "#4FB3D9", "mouth": "#8A6A62"},
            "hair": "short", "top_style": "armor", "bottom_style": "pants",
            "shoes": 3, "accent_parts": ["shoulders", "belt", "gloves"], "face": "serious",
            "details": "蓝钢胸甲配冰蓝肩甲，护手与战靴压深。",
        },
    },
    {
        "id": "lava_mage",
        "name": "熔岩术士",
        "tag": "法师",
        "recipe": {
            "name": "熔岩术士",
            "colors": {"skin": "#C98F6A", "hair": "#2A1A16", "top": "#6B2B22", "bottom": "#2A1C1A",
                       "shoes": "#1A1210", "accent": "#FF8A3D", "eye": "#FFD166", "mouth": "#6B332C"},
            "hair": "ponytail", "top_style": "robe", "bottom_style": "pants",
            "shoes": 2, "accent_parts": ["belt", "gloves"], "face": "glow",
            "details": "暗红长袍，金色瞳光，袍角被岩浆烧出亮边。",
        },
    },
    {
        "id": "forest_ranger",
        "name": "林地游侠",
        "tag": "游侠",
        "recipe": {
            "name": "林地游侠",
            "colors": {"skin": "#DDAF82", "hair": "#5A3B22", "top": "#4F6B3A", "bottom": "#3B3227",
                       "shoes": "#2A231B", "accent": "#A8C36B", "eye": "#6B8E4E", "mouth": "#8A5A48"},
            "hair": "short", "top_style": "jacket", "bottom_style": "pants",
            "shoes": 2, "accent_parts": ["belt", "scarf"], "face": "calm",
            "details": "苔绿猎装，浅绿围巾，方便在丛林里隐去身形。",
        },
    },
    {
        "id": "abyss_diver",
        "name": "深渊潜行者",
        "tag": "深海",
        "recipe": {
            "name": "深渊潜行者",
            "colors": {"skin": "#B9D2CE", "hair": "#1E3A3E", "top": "#1F4E5A", "bottom": "#16323A",
                       "shoes": "#0E1F25", "accent": "#49D6C8", "eye": "#7BF0E0", "mouth": "#5C7A78"},
            "hair": "hood", "top_style": "armor", "bottom_style": "pants",
            "shoes": 3, "accent_parts": ["gloves"], "face": "glow",
            "details": "深潜头罩与青绿甲片，眼缝透出荧光。",
        },
    },
    {
        "id": "ender_walker",
        "name": "末影旅人",
        "tag": "末地",
        "recipe": {
            "name": "末影旅人",
            "colors": {"skin": "#1B1622", "hair": "#0E0A14", "top": "#2A1F3D", "bottom": "#1A1426",
                       "shoes": "#0D0912", "accent": "#B07BE8", "eye": "#D9A6FF", "mouth": "#3A2A48"},
            "hair": "hood", "top_style": "robe", "bottom_style": "pants",
            "shoes": 2, "accent_parts": ["scarf", "belt"], "face": "glow",
            "details": "近乎全黑的兜帽长袍，只有紫色眼睛发亮。",
        },
    },
    {
        "id": "sakura",
        "name": "樱花巫女",
        "tag": "和风",
        "recipe": {
            "name": "樱花巫女",
            "colors": {"skin": "#F2CFBC", "hair": "#E88BAE", "top": "#F5E6EC", "bottom": "#C94F6D",
                       "shoes": "#8E3A4E", "accent": "#FFD3E2", "eye": "#B84A6E", "mouth": "#A34E63"},
            "hair": "long", "top_style": "robe", "bottom_style": "skirt",
            "shoes": 1, "accent_parts": ["belt", "scarf"], "face": "smile",
            "details": "粉白巫女服，长发及腰，腰带是深樱色。",
        },
    },
    {
        "id": "engineer",
        "name": "机械工兵",
        "tag": "工业",
        "recipe": {
            "name": "机械工兵",
            "colors": {"skin": "#D9A87C", "hair": "#4A4038", "top": "#C9A227", "bottom": "#4A4A4A",
                       "shoes": "#2B2B2B", "accent": "#7EC8E3", "eye": "#5AA9C9", "mouth": "#7A5A48"},
            "hair": "helmet", "top_style": "armor", "bottom_style": "pants",
            "shoes": 3, "accent_parts": ["shoulders", "gloves", "belt"], "face": "serious",
            "details": "黄色工程甲，蓝色护目镜面罩，手套沾着机油。",
        },
    },
]


def templates() -> list[dict]:
    out = []
    for item in TEMPLATES:
        recipe = normalize_recipe(item["recipe"])
        out.append({
            "id": item["id"],
            "name": item["name"],
            "tag": item["tag"],
            "details": recipe["details"],
            "colors": list(recipe["colors"].values())[:6],
            "recipe": recipe,
        })
    return out


# ---------------------------------------------------------------- AI 生成

# ---------------------------------------------------------------- AI 生成
# 分两段生成：先画底层（name/notes/palette/parts，36 面），再画外层（overlay，36 面）。
# 单次要求模型输出 72 个面的 JSON 非常容易被 max_tokens 截断（真机上表现为
# 「JSON 解析失败」），拆成两段后每段输出减半，成功率高得多。

COMMON_RULES = """尺寸（必须逐行对齐，少一个字符整张图就会错位）：
- head / hat：六个面都是 8 列 × 8 行
- body / jacket：front、back 是 8 列 × 12 行；left、right 是 4 列 × 12 行；top、bottom 是 8 列 × 4 行
- 手臂、腿及其外层：front、back、left、right 是 4 列 × 12 行；top、bottom 是 4 列 × 4 行

字符规则：
1. 一个字符就是一个像素，字符必须是 palette 的键，建议用 0-9 与 a-z
2. "." 表示透明；底层六个部位 36 个面必须完整填满，不得出现透明像素（否则头顶/身体会破洞），只有外层可以大量使用 "."
3. 每行长度必须完全一致；不要带引号、逗号、空格或行号

精致度硬指标（达不到会被打回重画）：
1. 调色板 10-16 色；每种主色至少给亮、中、暗 3 档，肤色和头发各 4 档
2. 除 top / bottom 外，每个面至少用 4 种字符；head.front 至少 6 种
3. 渐变用棋盘格抖动（相邻像素交替两档色），不要一条直线分界
4. 眼睛画 2×2：外圈深色、内部亮色、左上 1 px 高光；眉毛 1 行、鼻影 1 px、嘴 2 px
5. 头发要看出走向：头顶发旋、鬓角、发梢，亮部集中在受光侧
6. 衣服要有结构：领口、门襟、袖口、腰带、下摆、缝线、磨损或金属扣
7. 左右手臂、左右腿镜像一致，但允许 1 px 不对称的高光或挂饰
8. 不要用随机噪点填满，不要大面积纯色；暗部也要有色相变化
"""

SYSTEM_PROMPT = """你是《我的世界》皮肤画师，作品要在 3D 预览里经得起放大看。你要从零画出 64×64 双层皮肤的【底层】：
完整的人物身体，共 6 个部位 36 个面。每个像素都由你决定，不要给配色方案，不要套模板。
（外层 overlay 会在下一步单独画，这次不用输出 overlay。）

只输出 JSON：
{
  "name": "2-6 个汉字",
  "notes": "一句话说明设计",
  "palette": {"0": "#RRGGBB", "1": "#RRGGBB", "...": "10-16 色"},
  "parts": {
    "head":      {"front": ["8 行 × 8 字符"], "back": [...], "left": [...], "right": [...], "top": [...], "bottom": [...]},
    "body":      {"front": ["12 行 × 8 字符"], "back": [...], "left": [...], "right": [...], "top": [...], "bottom": [...]},
    "right_arm": {"front": ["12 行 × 4 字符"], "back": [...], "left": [...], "right": [...], "top": [...], "bottom": [...]},
    "left_arm":  {"front": ["12 行 × 4 字符"], "back": [...], "left": [...], "right": [...], "top": [...], "bottom": [...]},
    "right_leg": {"front": ["12 行 × 4 字符"], "back": [...], "left": [...], "right": [...], "top": [...], "bottom": [...]},
    "left_leg":  {"front": ["12 行 × 4 字符"], "back": [...], "left": [...], "right": [...], "top": [...], "bottom": [...]}
  }
}

""" + COMMON_RULES + """
外层预留：下一步会有帽子、外套、袖口、裤腿叠在你的底层上面，
所以领口、袖口、腰带处要画出分层结构，底层的这些位置颜色略深。

主题：{topic}
{feedback}
"""

SYSTEM_OVERLAY_PROMPT = """你是《我的世界》皮肤画师。底层人物已经画好，现在由你从零画它的【外层 overlay】：
帽子、外套、左右袖口、左右裤腿，共 6 块 36 个面。外层叠在底层之上，透明处会露出底层。
必须沿用给定的调色板（可少量补色，键接着往下排）。

只输出 JSON：
{
  "overlay": {
    "hat":          {"front": ["8 行 × 8 字符"], "back": [...], "left": [...], "right": [...], "top": [...], "bottom": [...]},
    "jacket":       {"front": ["12 行 × 8 字符"], "back": [...], "left": [...], "right": [...], "top": [...], "bottom": [...]},
    "right_sleeve": {"front": ["12 行 × 4 字符"], "back": [...], "left": [...], "right": [...], "top": [...], "bottom": [...]},
    "left_sleeve":  {"front": ["12 行 × 4 字符"], "back": [...], "left": [...], "right": [...], "top": [...], "bottom": [...]},
    "right_pant":   {"front": ["12 行 × 4 字符"], "back": [...], "left": [...], "right": [...], "top": [...], "bottom": [...]},
    "left_pant":    {"front": ["12 行 × 4 字符"], "back": [...], "left": [...], "right": [...], "top": [...], "bottom": [...]}
  }
}

""" + COMMON_RULES + """
外层专有要求：
1. 六块（hat、jacket、right_sleeve、left_sleeve、right_pant、left_pant）一块都不能少
2. 外层不要整块盖住底层：帽檐 1-2 行、外套敞开露门襟、袖口 2 行、裤腿 2-3 行；
   每块正面至少 25% 是非透明像素，其余留 "."，让底层透出来
3. 外层明暗比底层强一档，形成凸起的立体感
4. 【不要挡住眼睛】先看 context 里的「底层画布」，找到 head.front 上眼睛实际画在哪一行。
   hat.front 的标准眼睛窗口（第 5、6 行第 3-6 列，1 起算）必须全部是 "."，
   其余位置按帽檐/刘海正常画，不要把整张脸都盖住。
   整块脸罩、头盔面罩、口罩一律不要——那会把底层的五官全糊住。
   帽子侧面/背面/顶面可以正常画满（后脑和头顶本来就该被盖住）。
5. 外套同理：领口可以高一点，但不要盖住下巴以上；袖口 / 裤腿只盖下半段。

主题：{topic}
给定的调色板、底层完整画布与设计说明（必须照着底层画布对齐）：
{context}
{feedback}
"""

SYSTEM_RETOUCH_PROMPT = """你是《我的世界》皮肤画师。下面会给你一张已经画好的 64×64 双层皮肤画布，
用户要求修改它。你只输出【需要改动的部位】，其余部位保持原样，绝对不要重复输出没有变化的部位。

只输出 JSON：
{
  "notes": "更新后的一句话设计说明",
  "palette_add": {"x": "#RRGGBB", "...": "只能新增调色板里没有用过的键；已有键的颜色不可修改"},
  "parts":   {"head": {"front": ["8 行 × 8 字符"], "...": "六个面"}, "...": "只放要改的部位"},
  "overlay": {"hat": {"front": ["8 行 × 8 字符"], "...": "六个面"}, "...": "只放要改的外层块"}
}

""" + COMMON_RULES + """
修改要求：
1. 没被用户点名的部位 / 外层块，一律不要输出
2. 改动要与未改动部位风格统一：沿用原调色板（可用 palette_add 补色），明暗关系一致
3. 全局性修改（如「整体换冷色调」）要输出所有受影响的部位，逐面重新上色
4. 不要输出整张画布的完整拷贝，不要输出解释文字
5. 最小改动：只改用户明确要求的那部分像素；不要顺手重画没被点名的部位，
   不要新增用户没要求的装饰、斑块、挂件，不要挪动没被点名的五官或轮廓
6. 要给某个部位换色，就在该部位的重画行里使用调色板已有的色键，或在 palette_add 里
   用一个画布调色板中尚未占用的新键；绝对不能用 palette_add 覆盖已有键——
   那会把画布别处使用同一键的像素一起改色，产生散落的怪色块
7. 画布调色板已用的键都在「当前画布 JSON」的 palette 里，新增颜色前先查一遍哪些键是空的
8. 底层部位（头、身体、四肢）必须画满，不能留 "." 透明像素；只改外层时才允许透明

用户的修改要求：{instruction}

{feedback}
"""


def _build_retouch_messages(instruction: str, canvas: dict, feedback: str = "") -> list[dict]:
    system = (SYSTEM_RETOUCH_PROMPT
              .replace("{instruction}", instruction.strip() or "整体微调")
              .replace("{feedback}", ("上一版的问题：" + feedback) if feedback else ""))
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": "当前画布 JSON：\n"
         + json.dumps(canvas, ensure_ascii=False)
         + "\n\n请按修改要求输出 JSON。"},
    ]


PALETTE_CHARS = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _free_palette_key(used: set[str]) -> str:
    for ch in PALETTE_CHARS:
        if ch not in used:
            return ch
    return ""


def _remap_block_chars(block: dict, remap: dict[str, str]) -> dict:
    """把模型这次输出里复用的旧色键替换成新分配的键；旧画布不受影响。"""
    if not remap or not isinstance(block, dict):
        return block
    out: dict = {}
    for part, faces in block.items():
        if not isinstance(faces, dict):
            out[part] = faces
            continue
        nf: dict = {}
        for face, rows in faces.items():
            if isinstance(rows, list):
                nf[face] = ["".join(remap.get(ch, ch) for ch in str(r)) for r in rows]
            elif isinstance(rows, str):
                nf[face] = "".join(remap.get(ch, ch) for ch in rows)
            else:
                nf[face] = rows
        out[part] = nf
    return out


def _used_chars(block: dict) -> set[str]:
    used: set[str] = set()
    if not isinstance(block, dict):
        return used
    for faces in block.values():
        if not isinstance(faces, dict):
            continue
        for rows in faces.values():
            if isinstance(rows, list):
                for r in rows:
                    used.update(str(r))
            elif isinstance(rows, str):
                used.update(rows)
    return used - {".", " ", "_", "-"}


def _topic_text(prompt: str, base: dict | None) -> str:
    topic = prompt.strip() or "一个原创角色"
    if base:
        brief = {
            "参考风格": base.get("name"),
            "配色倾向": base.get("colors"),
            "细节": base.get("details"),
        }
        topic += (
            "\n\n用户选了一个风格参考，请只借鉴它的气质与配色倾向，"
            "画面必须由你从零绘制，不要照搬任何现成图案：\n"
            + json.dumps(brief, ensure_ascii=False)
        )
    return topic


def _build_messages(prompt: str, base: dict | None, feedback: str = "") -> list[dict]:
    system = SYSTEM_PROMPT.replace("{topic}", _topic_text(prompt, base)).replace(
        "{feedback}", ("\n上一版的问题，本次必须修正：\n" + feedback) if feedback else ""
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": "请开始逐像素作画，直接输出 JSON。"},
    ]


def _build_overlay_messages(prompt: str, base: dict | None, palette: dict,
                            notes: str, feedback: str = "",
                            base_parts: dict | None = None) -> list[dict]:
    ctx = {
        "palette": palette,
        "name": notes,
        "设计说明": notes,
    }
    # 把底层完整画布原样给外层看：眼睛画在哪、领口/袖口在哪，照着它对齐，
    # 外层就不会瞎猜位置把脸糊住。底层约 1600 个字符，token 成本很低。
    try:
        base_norm = _normalize_parts(base_parts or {})
        if base_norm:
            ctx["底层画布（36 面，必须照此对齐；眼睛在第 5、6 行第 3-6 列）"] = base_norm
    except Exception:
        pass
    context = json.dumps(ctx, ensure_ascii=False)
    system = SYSTEM_OVERLAY_PROMPT.replace("{topic}", _topic_text(prompt, base)).replace(
        "{context}", context
    ).replace(
        "{feedback}", ("\n上一版的问题，本次必须修正：\n" + feedback) if feedback else ""
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": "请开始画外层，直接输出 JSON。"},
    ]


# ---------------------------------------------------------------- 存储

class SkinManager:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.states: dict[str, dict] = {}
        SKINS_DIR.mkdir(parents=True, exist_ok=True)

    def reload(self) -> None:
        """清掉内存缓存，重新从磁盘读（导入备份后用）。"""
        with self.lock:
            self.states.clear()

    def _dir(self, sid: str) -> Path:
        return SKINS_DIR / sid

    def _meta_path(self, sid: str) -> Path:
        return self._dir(sid) / "meta.json"

    def _png_path(self, sid: str) -> Path:
        return self._dir(sid) / "skin.png"

    # ---- 读取
    def _load(self, sid: str) -> dict:
        if sid in self.states:
            return self.states[sid]["meta"]
        meta = read_json(self._meta_path(sid), None)
        if not isinstance(meta, dict):
            raise KeyError(sid)
        self.states[sid] = {"meta": meta, "cancel": threading.Event()}
        return meta

    def _persist(self, sid: str) -> None:
        st = self.states.get(sid)
        if not st:
            return
        write_json(self._meta_path(sid), st["meta"])

    def public(self, sid: str) -> dict:
        meta = self._load(sid)
        has_png = self._png_path(sid).exists()
        return {
            "id": meta["id"],
            "name": meta.get("name") or "未命名皮肤",
            "status": meta.get("status", "ready"),
            "error": meta.get("error"),
            "error_detail": meta.get("error_detail"),
            "mode": meta.get("mode"),
            "retouching": bool(meta.get("retouching")),
            "can_retouch": meta.get("mode") == "pixels"
            and isinstance((meta.get("recipe") or {}).get("parts"), dict),
            "palette": meta.get("palette") or [],
            "notes": meta.get("notes") or "",
            "canvas_stats": meta.get("canvas_stats"),
            "recipe": meta.get("recipe"),
            "template": meta.get("template"),
            "prompt": meta.get("prompt", ""),
            "version": meta.get("version", 1),
            "created_at": meta.get("created_at"),
            "updated_at": meta.get("updated_at"),
            "has_png": has_png,
            "png": f"/api/skins/{sid}/png?v={meta.get('version', 1)}" if has_png else None,
        }

    def list(self) -> list[dict]:
        items = []
        for folder in SKINS_DIR.iterdir() if SKINS_DIR.exists() else []:
            if not folder.is_dir():
                continue
            try:
                items.append(self.public(folder.name))
            except KeyError:
                continue
        items.sort(key=lambda x: x.get("updated_at") or 0, reverse=True)
        return items

    # ---- 新建
    def create(self, payload: dict) -> dict:
        prompt = str(payload.get("prompt") or "").strip()
        tid = str(payload.get("template_id") or "").strip()
        name = str(payload.get("name") or "").strip()

        base = None
        if tid:
            for item in TEMPLATES:
                if item["id"] == tid:
                    base = normalize_recipe(item["recipe"])
                    break
            if base is None:
                raise ValueError("模板不存在")

        if not prompt and base is None:
            raise ValueError("请填写皮肤主题，或选择一个模板")

        sid = new_id("s_")
        folder = self._dir(sid)
        folder.mkdir(parents=True, exist_ok=True)

        # 只选了模板、没写主题：把模板当成风格参考，仍然由 AI 从零画
        if not prompt and base is not None:
            prompt = str(base.get("name") or "参考所选风格").strip()

        meta = {
            "id": sid,
            "name": name or "生成中…",
            "status": "generating",
            "error": None,
            "recipe": None,
            "palette": [],
            "mode": None,
            "template": tid or None,
            "prompt": prompt,
            "version": 1,
            "created_at": now_ts(),
            "updated_at": now_ts(),
            "log": [{"t": now_ts(), "msg": "开始设计…"}],
        }
        with self.lock:
            self.states[sid] = {"meta": meta, "cancel": threading.Event()}
            self._persist(sid)
        threading.Thread(target=self._generate, args=(sid, prompt, base), daemon=True,
                         name=f"skin-{sid}").start()
        return self.public(sid)

    def _log(self, sid: str, msg: str) -> None:
        with self.lock:
            st = self.states.get(sid)
            if not st:
                return
            meta = st["meta"]
            meta.setdefault("log", []).append({"t": now_ts(), "msg": msg})
            meta["log"] = meta["log"][-40:]
            self._persist(sid)

    def _ask_stage(self, sid: str, client: AIClient, cfg: dict, messages: list[dict],
                   feedback: str, label: str, attempt: int) -> dict | None:
        """发一次分段请求并解析。返回 dict；解析失败返回 None 并把 feedback 置好。

        网络/接口类错误（有 status）直接抛 AIError；本地解析类失败只消耗一次尝试。
        """
        try:
            content = client.chat(
                messages,
                json_mode=True,
                max_tokens=min(max(int(cfg.get("max_tokens", 8192) or 8192), 16000), 32000),
            )
        except AIError as exc:
            if getattr(exc, "status", None):
                raise
            content = ""
        try:
            data = extract_json(content) if content else None
            if data is not None and not isinstance(data, dict):
                raise AIError("模型返回结构不正确")
            return data
        except AIError as exc:
            if attempt >= 2:
                raise AIError(
                    str(exc) + f"。{label}已重试 3 版仍无法解析；"
                    "请调大设置里的 max_tokens、或换输出上限更高的模型后重试"
                )
            self._log(sid, f"{label}第 {attempt + 1} 版输出无法解析，让它重画…")
            feedback.append(
                "上一版输出不是完整 JSON（多半被输出长度截断）。重新输出完整 JSON；"
                "字符串数组每行不要加多余空格，不要输出任何解释文字。"
            )
            return None

    def _generate(self, sid: str, prompt: str, base: dict | None) -> None:
        st = self.states.get(sid)
        if not st:
            return
        meta = st["meta"]
        try:
            cfg = get_settings()
            if not cfg.get("api_key"):
                raise AIError("尚未配置 API Key，请先到设置页填写")

            client = AIClient(cfg)
            model = cfg.get("model")
            img: Image.Image | None = None
            stats: dict = {}
            palette_list: list[dict] = []
            merged: dict = {}
            recipe_only = False

            # ---------- 第 1 段：底层（36 面）
            fb_base: list[str] = []
            base_data: dict | None = None
            for attempt in range(3):
                if attempt == 0:
                    self._log(sid, f"调用 {model} 逐像素画底层（6 部位 36 面）…")
                else:
                    self._log(sid, f"重画底层第 {attempt + 1} 版（最多 3 版）…")
                messages = _build_messages(prompt, base, "\n".join(fb_base))
                data = self._ask_stage(sid, client, cfg, messages, fb_base, "底层", attempt)
                if data is None:
                    continue
                if isinstance(data.get("colors"), dict) and not isinstance(data.get("parts"), dict):
                    # 只给了配色配方、没给画布：不接受程序代画，打回让它自己逐像素画
                    recipe_only = True
                    fb_base.append("你只返回了配色配方（colors），没有逐像素画布。"
                                   "皮肤必须由你在 parts 里逐像素画出来，36 个面一个都不能少。")
                    self._log(sid, "模型只给了配色配方，已拒绝程序代画，要求重画")
                    continue
                cand = {"palette": data.get("palette"), "parts": data.get("parts")}
                img1, stats1, pal1 = build_from_parts(cand)
                if img1 is None:
                    fb_base.append("上一版的问题：" + describe_issues(stats1)
                                   + (f"；{stats1.get('reason')}" if stats1.get("reason") else "")
                                   + "。六个部位 36 个面必须全部画出，逐行对齐。")
                    self._log(sid, "本版底层不合格：" + str(stats1.get("reason") or describe_issues(stats1))[:120])
                    continue
                flats = stats1.get("flat") or []
                if attempt < 2 and len(flats) > 8:
                    fb_base.append("上一版的问题：" + describe_issues(stats1)
                                   + "。太素的面要用棋盘抖动补上亮/中/暗三档，不要大面积纯色。")
                    self._log(sid, f"底层能用，但有 {len(flats)} 个面太素，让它补明暗再画…")
                    continue
                base_data = {
                    "name": str(data.get("name") or "").strip(),
                    "notes": str(data.get("notes") or data.get("details") or "")[:200],
                    "palette": data.get("palette"),
                    "parts": data.get("parts"),
                    "overlay": data.get("overlay") if isinstance(data.get("overlay"), dict) else None,
                }
                stats = stats1
                palette_list = pal1
                img = img1
                break

            if base_data is None:
                if recipe_only:
                    raise AIError("模型连续三版只给了配色配方，没有逐像素画布；皮肤必须由 AI 亲手逐像素画")
                raise AIError("底层连续三版都没画合格：" + (describe_issues(stats) or "未知问题")
                              + "。可重试，或换更强的模型")

            # ---------- 第 2 段：外层（36 面）
            fb_over: list[str] = []
            palette_map = base_data.get("palette")
            prefill = base_data.get("overlay") if isinstance(base_data.get("overlay"), dict) else None
            overlay_ok = False
            if prefill:
                self._log(sid, "第 1 段已附带外层，直接校验…")
            merged = {}
            for attempt in range(3):
                if attempt > 0 or not prefill:
                    if attempt == 0:
                        self._log(sid, f"调用 {model} 逐像素画外层（6 块 36 面）…")
                    else:
                        self._log(sid, f"重画外层第 {attempt + 1} 版（最多 3 版）…")
                    messages = _build_overlay_messages(
                        prompt, base, palette_map, base_data.get("notes") or base_data.get("name") or "",
                        "\n".join(fb_over), base_data.get("parts"))
                    data = self._ask_stage(sid, client, cfg, messages, fb_over, "外层", attempt)
                    if data is None:
                        continue
                    ov = data.get("overlay") or data.get("outer") or data.get("parts")
                    if not isinstance(ov, dict) or not ov:
                        fb_over.append("你没有输出 overlay。必须输出 JSON，"
                                       "包含 hat、jacket、right_sleeve、left_sleeve、right_pant、left_pant 六块。")
                        self._log(sid, "本版没画外层，要求重画…")
                        continue
                else:
                    ov = prefill
                merged = {
                    "name": base_data.get("name"),
                    "notes": base_data.get("notes"),
                    "palette": palette_map,
                    "parts": base_data.get("parts"),
                    "overlay": ov,
                }
                img2, stats2, pal2 = build_from_parts(merged)
                if img2 is None:
                    fb_over.append("合并外层后不可用：" + str(stats2.get("reason") or "") + "。"
                                   + describe_issues(stats2))
                    self._log(sid, "合并外层后不可用：" + str(stats2.get("reason") or "")[:100])
                    continue
                missing_blocks = stats2.get("overlay_missing") or []
                if missing_blocks:
                    fb_over.append("缺外层块：" + "、".join(missing_blocks)
                                   + "。六块必须全部输出，每块正面至少 25% 非透明。")
                    self._log(sid, "外层缺块：" + "、".join(missing_blocks[:6]) + "，要求重画…")
                    stats, palette_list = stats2, pal2
                    continue
                if stats2.get("overlay_painted", 0) < 60:
                    fb_over.append("外层画得太空（几乎全是透明）。每块正面至少 25% 非透明像素。")
                    self._log(sid, "外层太空，要求重画…")
                    stats, palette_list = stats2, pal2
                    continue
                if stats2.get("hat_face_cover", 0) > EYE_ZONE_SLACK:
                    fb_over.append(
                        "帽子正面挡住了眼睛窗口：第 5、6 行第 3-6 列有 "
                        + str(stats2.get("hat_face_cover")) + " 个不透明像素。"
                        "hat.front 第 5、6 行第 3-6 列必须全部是 '.'；"
                        "先去 context 的底层画布里看清眼睛画在哪，再给眼睛留空，其余位置可正常画帽子。")
                    self._log(sid, f"帽子正面挡住眼睛（{stats2.get('hat_face_cover')} 像素），要求重画外层…")
                    stats, palette_list = stats2, pal2
                    continue
                img, stats, palette_list = img2, stats2, pal2
                overlay_ok = True
                break

            if not overlay_ok:
                # 外层始终不合格：先试「把帽子挡眼的像素挖空」——只挖标准眼睛窗口
                # （最多 8 像素），帽子其余部分保留。挖完仍不达标才退回单层。
                ov_src = merged.get("overlay") if isinstance(merged.get("overlay"), dict) else None
                if isinstance(ov_src, dict):
                    ov_norm = _normalize_parts(ov_src)
                    if punch_hat_face(ov_norm):
                        img3, stats3, pal3 = build_from_parts({
                            "palette": palette_map,
                            "parts": base_data.get("parts"),
                            "overlay": ov_norm,
                        })
                        if (img3 is not None
                                and not stats3.get("overlay_missing")
                                and stats3.get("overlay_painted", 0) >= 60
                                and stats3.get("hat_face_cover", 0) <= EYE_ZONE_SLACK):
                            merged["overlay"] = ov_norm
                            img, stats, palette_list = img3, stats3, pal3
                            overlay_ok = True
                            self._log(sid, "帽子挡住眼睛的像素已自动挖空，眼睛露出来了")
                if not overlay_ok:
                    # 还是不行：退回底层单层出图，总比失败强；
                    # stats 也要一起换回单层的，不能留外层残影
                    img, stats, palette_list = build_from_parts(
                        {"palette": palette_map, "parts": base_data.get("parts")})
                    if img is None:
                        raise AIError("外层连续三版都没画合格：" + (describe_issues(stats) or "未知问题"))
                    merged.pop("overlay", None)
                    self._log(sid, "外层多版未达标，先用单层版本交付（可重新生成再要双层）")

            merged_final = {
                "name": base_data.get("name"),
                "notes": base_data.get("notes"),
                "palette": palette_map,
                "parts": base_data.get("parts"),
                "overlay": (merged.get("overlay") if isinstance(merged.get("overlay"), dict) else None),
            }
            if self.states.get(sid) is not st:
                return
            img.save(self._png_path(sid), format="PNG")

            with self.lock:
                meta["mode"] = "pixels"
                meta["recipe"] = merged_final if merged_final.get("overlay") else {
                    "name": base_data.get("name"), "notes": base_data.get("notes"),
                    "palette": palette_map, "parts": base_data.get("parts"),
                }
                meta["palette"] = palette_list
                meta["canvas_stats"] = {k: v for k, v in stats.items() if k != "mode"}
                meta["notes"] = str(base_data.get("notes") or "")[:200]
                name = str(base_data.get("name") or "").strip()
                if name:
                    meta["name"] = name[:24]
                meta["status"] = "ready"
                meta["error"] = None
                meta["error_detail"] = None
                meta["updated_at"] = now_ts()
                layers = 2 if stats.get("overlay_faces") else 1
                meta.setdefault("log", []).append({
                    "t": now_ts(),
                    "msg": (f"逐像素画完：底层 {stats.get('faces', 0)} 个面、"
                            f"外层 {stats.get('overlay_faces', 0)} 个面、"
                            f"{stats.get('colors', 0)} 种颜色、{layers} 层（分段生成）"),
                })
                self._persist(sid)
        except BaseException as exc:  # noqa: BLE001
            if self.states.get(sid) is not st:
                return
            detail = str(exc) or exc.__class__.__name__
            diag = getattr(exc, "detail", None)
            with self.lock:
                meta["status"] = "error"
                meta["error"] = detail
                meta["error_detail"] = diag if isinstance(diag, dict) else None
                meta["updated_at"] = now_ts()
                meta.setdefault("log", []).append({
                    "t": now_ts(), "msg": "失败：" + detail, "level": "error"
                })
                self._persist(sid)
            try:
                (self._dir(sid) / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            except Exception:
                pass

    # ---- AI 二次修改（局部改画，不从零重画）
    @staticmethod
    def _merge_block(old_block: dict, new_block: dict) -> dict:
        """按「部位 → 面」粒度合并：新面覆盖旧面，没改的面原样保留。"""
        merged: dict = {}
        for part, faces in (old_block or {}).items():
            merged[part] = dict(faces) if isinstance(faces, dict) else faces
        for part, faces in (new_block or {}).items():
            base = merged.get(part)
            base = dict(base) if isinstance(base, dict) else {}
            if isinstance(faces, dict):
                base.update(faces)
            else:
                base = faces
            merged[part] = base
        return merged

    def retouch(self, sid: str, text: str) -> dict:
        meta = self._load(sid)
        text = (text or "").strip()
        if not text:
            raise ValueError("写一句要改什么，例如：把外套改成酒红色，加金色滚边")
        if meta.get("status") == "generating":
            raise ValueError("上一次任务还没结束，请稍等")
        recipe = meta.get("recipe") if isinstance(meta.get("recipe"), dict) else {}
        if meta.get("mode") != "pixels" or not isinstance(recipe.get("parts"), dict):
            raise ValueError("这只皮肤没有 AI 像素画布（导入的 PNG 或旧版皮肤），"
                             "暂不支持 AI 修改；可以重新生成一张，或用画笔手工改")
        with self.lock:
            meta["status"] = "generating"
            meta["error"] = None
            meta["error_detail"] = None
            meta["retouching"] = True
            meta.setdefault("log", []).append({"t": now_ts(), "msg": f"AI 修改：{text[:60]}"})
            meta["log"] = meta["log"][-40:]
            self._persist(sid)
        threading.Thread(target=self._retouch, args=(sid, text), daemon=True,
                         name=f"skin-retouch-{sid}").start()
        return self.public(sid)

    def _retouch(self, sid: str, text: str) -> None:
        st = self.states.get(sid)
        if not st:
            return
        meta = st["meta"]
        img: Image.Image | None = None
        stats: dict = {}
        palette_list: list[dict] = []
        try:
            cfg = get_settings()
            if not cfg.get("api_key"):
                raise AIError("尚未配置 API Key，请先到设置页填写")
            client = AIClient(cfg)
            recipe = meta.get("recipe") or {}
            old_palette = recipe.get("palette") if isinstance(recipe.get("palette"), dict) else {}
            old_parts = _normalize_parts(recipe.get("parts") or {})
            old_overlay = _normalize_parts(recipe.get("overlay") or {}) \
                if isinstance(recipe.get("overlay"), dict) else {}
            canvas = {"palette": old_palette, "parts": old_parts}
            if old_overlay:
                canvas["overlay"] = old_overlay

            feedback: list[str] = []
            merged: dict | None = None
            new_notes = ""
            for attempt in range(3):
                if attempt == 0:
                    self._log(sid, "AI 正在按你的要求修改画布…")
                else:
                    self._log(sid, f"重画修改第 {attempt + 1} 版（最多 3 版）…")
                messages = _build_retouch_messages(text, canvas, "\n".join(feedback))
                data = self._ask_stage(sid, client, cfg, messages, feedback, "修改", attempt)
                if data is None:
                    continue
                new_parts = _normalize_parts(data.get("parts")) if isinstance(data.get("parts"), dict) else {}
                new_overlay = _normalize_parts(data.get("overlay")) if isinstance(data.get("overlay"), dict) else {}
                pal_add = data.get("palette_add") if isinstance(data.get("palette_add"), dict) else {}
                # palette_add 只当作「新增颜色」：模型若拿已有键配新颜色，给它换一个空键并只重映射
                # 本次输出的行；否则旧画布所有用该键的像素会被一起改色，出现散落的怪色块。
                remap: dict[str, str] = {}
                clean_add: dict[str, str] = {}
                for raw_k, raw_v in pal_add.items():
                    k = str(raw_k)
                    if len(k) != 1 or k in ". _-":
                        continue
                    col = parse_color(raw_v)
                    if col is None:
                        continue
                    if k in old_palette:
                        if parse_color(old_palette.get(k)) == col:
                            continue
                        nk = _free_palette_key(set(old_palette) | set(clean_add))
                        if nk:
                            remap[k] = nk
                            clean_add[nk] = raw_v
                    else:
                        clean_add[k] = raw_v
                if remap:
                    new_parts = _remap_block_chars(new_parts, remap)
                    new_overlay = _remap_block_chars(new_overlay, remap)
                if not new_parts and not new_overlay and not clean_add:
                    feedback.append("你没有输出任何有效修改。至少输出 parts / overlay / palette_add 之一，"
                                    "且只包含被要求改动的部位；已有色键不能改色，新颜色请用空键。")
                    self._log(sid, "本版没有改动内容，要求重画…")
                    continue
                merged_parts = self._merge_block(old_parts, new_parts)
                merged_overlay = self._merge_block(old_overlay, new_overlay)
                new_palette = dict(old_palette)
                new_palette.update(clean_add)
                if merged_parts == old_parts and merged_overlay == old_overlay and new_palette == old_palette:
                    feedback.append("这一版和当前画布一模一样，没有产生任何改动。请真正修改用户点名的部位，"
                                    "不要原样拷贝旧画布。")
                    self._log(sid, "本版输出与当前画布完全相同，要求重画…")
                    continue
                # 丢掉不再被引用的旧色，避免多次修改后调色板越滚越大
                used_chars = _used_chars(merged_parts) | _used_chars(merged_overlay)
                new_palette = {k: v for k, v in new_palette.items() if k in used_chars} or new_palette
                cand = {
                    "palette": new_palette,
                    "parts": merged_parts,
                    "overlay": merged_overlay,
                }
                if not cand["overlay"]:
                    cand.pop("overlay")
                img2, stats2, pal2 = build_from_parts(cand)
                if img2 is None:
                    feedback.append("修改后的画布不可用：" + str(stats2.get("reason") or "")
                                    + describe_issues(stats2)
                                    + "。只输出被要求改动的部位，每行宽度逐字符对齐。")
                    self._log(sid, "修改后校验不过：" + str(stats2.get("reason") or "")[:100])
                    continue
                if stats2.get("unknown"):
                    feedback.append("你用了调色板之外的字符：" + " ".join(stats2["unknown"])
                                    + "。每个字符必须是 palette 的键；要引入新颜色，先在 palette_add 里声明。")
                    self._log(sid, "本版用了调色板外的字符，要求重画…")
                    continue
                if stats2.get("hat_face_cover", 0) > EYE_ZONE_SLACK:
                    # 帽子正面挡住眼睛窗口：只挖眼睛那几格（修改场景不适合再让 AI 重画）
                    ov_hit = cand.get("overlay")
                    punched = punch_hat_face(ov_hit) if isinstance(ov_hit, dict) else 0
                    if punched:
                        img2, stats2, pal2 = build_from_parts(cand)
                        if img2 is None:
                            feedback.append("修改后的画布不可用：" + describe_issues(stats2))
                            continue
                        self._log(sid, f"帽子挡住眼睛的 {punched} 个像素已自动挖空")
                merged = cand
                img, stats, palette_list = img2, stats2, pal2
                new_notes = str(data.get("notes") or "").strip()[:200]
                break

            if merged is None:
                raise AIError("修改连续三版都没通过校验：" + (describe_issues(stats) or "模型没有输出有效修改")
                              + "。可重试，或换更强的模型")

            if self.states.get(sid) is not st:
                return
            img.save(self._png_path(sid), format="PNG")
            with self.lock:
                new_recipe = {
                    "name": recipe.get("name"),
                    "notes": new_notes or recipe.get("notes") or "",
                    "palette": merged["palette"],
                    "parts": merged["parts"],
                }
                if merged.get("overlay"):
                    new_recipe["overlay"] = merged["overlay"]
                meta["mode"] = "pixels"
                meta["recipe"] = new_recipe
                meta["palette"] = palette_list
                meta["canvas_stats"] = {k: v for k, v in stats.items() if k != "mode"}
                if new_notes:
                    meta["notes"] = new_notes
                meta["version"] = int(meta.get("version", 1)) + 1
                meta["retouching"] = False
                meta["status"] = "ready"
                meta["error"] = None
                meta["error_detail"] = None
                meta["updated_at"] = now_ts()
                meta.setdefault("log", []).append({
                    "t": now_ts(),
                    "msg": (f"AI 修改完成（v{meta['version']}）：底层 {stats.get('faces', 0)} 面、"
                            f"外层 {stats.get('overlay_faces', 0)} 面、{stats.get('colors', 0)} 色"),
                })
                self._persist(sid)
        except BaseException as exc:  # noqa: BLE001
            if self.states.get(sid) is not st:
                return
            detail = str(exc) or exc.__class__.__name__
            diag = getattr(exc, "detail", None)
            with self.lock:
                meta["status"] = "error"
                meta["error"] = detail
                meta["error_detail"] = diag if isinstance(diag, dict) else None
                meta["retouching"] = False
                meta["updated_at"] = now_ts()
                meta.setdefault("log", []).append({
                    "t": now_ts(), "msg": "修改失败：" + detail, "level": "error"
                })
                self._persist(sid)
            try:
                (self._dir(sid) / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            except Exception:
                pass

    # ---- 修改
    def save_png(self, sid: str, data_url: str, name: str | None = None) -> dict:
        meta = self._load(sid)
        raw = self._decode_data_url(data_url)
        img = self._validate_png(raw)
        target = self._png_path(sid)
        img.save(target, format="PNG")
        with self.lock:
            meta["version"] = int(meta.get("version", 1)) + 1
            meta["updated_at"] = now_ts()
            if name:
                meta["name"] = str(name).strip()[:24]
            meta["status"] = "ready"
            self._persist(sid)
        return self.public(sid)

    def import_png(self, payload: bytes, name: str = "") -> dict:
        img = self._validate_png(payload)
        sid = new_id("s_")
        folder = self._dir(sid)
        folder.mkdir(parents=True, exist_ok=True)
        img.save(self._png_path(sid), format="PNG")
        base = normalize_recipe({})
        meta = {
            "id": sid,
            "name": (name or "导入的皮肤").strip()[:24],
            "status": "ready",
            "error": None,
            "recipe": base,
            "template": None,
            "prompt": "",
            "version": 1,
            "created_at": now_ts(),
            "updated_at": now_ts(),
            "log": [{"t": now_ts(), "msg": "从 PNG 导入"}],
        }
        with self.lock:
            self.states[sid] = {"meta": meta, "cancel": threading.Event()}
            self._persist(sid)
        return self.public(sid)

    def duplicate(self, sid: str) -> dict:
        src = self._load(sid)
        new_id_ = new_id("s_")
        folder = self._dir(new_id_)
        folder.mkdir(parents=True, exist_ok=True)
        src_png = self._png_path(sid)
        if src_png.exists():
            folder.joinpath("skin.png").write_bytes(src_png.read_bytes())
        # 深拷贝：log / palette 等列表不能和原皮肤共用，否则改副本会污染原件
        meta = copy.deepcopy(src)
        meta.update({
            "id": new_id_,
            "name": (src.get("name") or "皮肤") + " 副本",
            "created_at": now_ts(),
            "updated_at": now_ts(),
            "version": 1,
            "status": "ready",
            "error": None,
        })
        with self.lock:
            self.states[new_id_] = {"meta": meta, "cancel": threading.Event()}
            self._persist(new_id_)
        return self.public(new_id_)

    def delete(self, sid: str) -> None:
        with self.lock:
            self.states.pop(sid, None)
        folder = self._dir(sid)
        if folder.exists():
            for child in folder.iterdir():
                try:
                    child.unlink()
                except OSError:
                    pass
            try:
                folder.rmdir()
            except OSError:
                pass

    # ---- 工具
    @staticmethod
    def _decode_data_url(data_url: str) -> bytes:
        text = str(data_url or "").strip()
        if text.startswith("data:"):
            text = text.split(",", 1)[-1]
        try:
            return base64.b64decode(text, validate=False)
        except Exception as exc:
            raise ValueError("图片数据不合法") from exc

    @staticmethod
    def _validate_png(raw: bytes) -> Image.Image:
        try:
            img = Image.open(io.BytesIO(raw))
            img.load()
        except Exception as exc:
            raise ValueError("无法识别的 PNG") from exc
        if img.size not in ((64, 64), (64, 32)):
            raise ValueError("皮肤必须是 64×64 或 64×32，当前为 %d×%d" % img.size)
        if img.mode != "RGBA":
            img = img.convert("RGBA")
        if img.size == (64, 32):
            # 旧版皮肤补成 64×64（下半部分透明）
            canvas = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            canvas.paste(img, (0, 0))
            img = canvas
        return img
