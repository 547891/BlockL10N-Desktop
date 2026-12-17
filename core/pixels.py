"""字符画 → PNG。

模型不再是"给配色、由程序套模板"，而是把每个像素画出来：
一行一个 Y，一个字符一个像素，字符在 palette 里查颜色。
这一层只负责把字符画准确落成图片，容错但可审计。
"""
from __future__ import annotations

import re
from typing import Any

from PIL import Image

TRANSPARENT = "."
NULL_CHARS = {".", " ", "_", "-"}
MAX_PALETTE = 48  # 多次 AI 修改会不断补色，别在 24 色处截断丢掉后面的键


def parse_color(value: Any) -> tuple[int, int, int, int] | None:
    """接受 #RGB / #RRGGBB / #RRGGBBAA / [r,g,b] / {"r":..} / "r,g,b"。"""
    if value is None:
        return None
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        if s.startswith("#"):
            s = s[1:]
        if re.fullmatch(r"[0-9a-fA-F]{3}", s):
            return tuple(int(ch * 2, 16) for ch in s) + (255,)  # type: ignore[return-value]
        if re.fullmatch(r"[0-9a-fA-F]{6}", s):
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), 255)
        if re.fullmatch(r"[0-9a-fA-F]{8}", s):
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), int(s[6:8], 16))
        parts = re.split(r"[\s,]+", s)
        if len(parts) in (3, 4) and all(p.isdigit() for p in parts):
            vals = [max(0, min(255, int(p))) for p in parts]
            if len(vals) == 3:
                vals.append(255)
            return tuple(vals)  # type: ignore[return-value]
        named = _NAMED.get(s.lower())
        return named
    if isinstance(value, (list, tuple)) and len(value) in (3, 4):
        try:
            vals = [max(0, min(255, int(v))) for v in value]
        except (TypeError, ValueError):
            return None
        if len(vals) == 3:
            vals.append(255)
        return tuple(vals)  # type: ignore[return-value]
    if isinstance(value, dict):
        if {"r", "g", "b"} <= set(value):
            return parse_color([value["r"], value["g"], value["b"], value.get("a", 255)])
    return None


_NAMED = {
    "white": (255, 255, 255, 255), "black": (0, 0, 0, 255),
    "red": (200, 60, 60, 255), "green": (76, 150, 90, 255),
    "blue": (70, 110, 180, 255), "yellow": (226, 196, 84, 255),
    "gray": (128, 128, 128, 255), "grey": (128, 128, 128, 255),
    "brown": (122, 85, 58, 255), "purple": (140, 100, 180, 255),
    "orange": (222, 140, 62, 255), "pink": (222, 130, 160, 255),
}


def parse_palette(obj: Any) -> dict[str, tuple[int, int, int, int]]:
    """把模型给的调色板规整成 {单字符: RGBA}。"""
    out: dict[str, tuple[int, int, int, int]] = {}
    if isinstance(obj, dict):
        items = obj.items()
    elif isinstance(obj, list):
        items = []
        for item in obj:
            if isinstance(item, dict):
                key = item.get("key") or item.get("char") or item.get("k")
                val = item.get("color") or item.get("hex") or item.get("value") or item.get("v")
                if key:
                    items.append((key, val))
            elif isinstance(item, str) and len(item) >= 2:
                items.append((item[0], item[1:]))
    else:
        return out

    for key, val in items:
        if not isinstance(key, str) or len(key) != 1:
            continue
        if key in NULL_CHARS:
            continue
        color = parse_color(val)
        if color is None:
            continue
        out[key] = color
        if len(out) >= MAX_PALETTE:
            break
    return out


def clean_rows(raw: Any) -> list[str]:
    """把模型返回的画布行清洗成纯字符行。

    去掉 Markdown 围栏、行号前缀（"12| ...."）、首尾引号与逗号，
    但保留行内内容——每个字符都是像素，不能乱删。
    """
    if isinstance(raw, str):
        text = raw.strip()
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        lines = text.splitlines()
    elif isinstance(raw, list):
        lines = [str(x) if x is not None else "" for x in raw]
    else:
        return []

    out: list[str] = []
    for line in lines:
        if not isinstance(line, str):
            continue
        s = line.rstrip("\r\n")
        s = re.sub(r'^\s*"\s*', "", s)          # 数组元素前引号
        s = re.sub(r'\s*",?\s*$', "", s)        # 数组元素后引号+逗号
        s = re.sub(r"^\s*\d+\s*[|:]\s?", "", s)  # 行号 "12| "
        s = re.sub(r"^[\u2502\u2503]\s?", "", s)  # 竖线
        if not s or s.startswith("```"):
            continue
        out.append(s)
    return out


def render_canvas(
    rows: list[str],
    width: int,
    height: int,
    palette: dict[str, tuple[int, int, int, int]],
) -> tuple[Image.Image, dict]:
    """按行上色。短行右侧补透明，超长截断，未知字符记入 stats。"""
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    px = img.load()
    unknown: set[str] = set()
    painted = 0
    short_rows = 0
    empty_rows = 0

    for y in range(height):
        line = rows[y] if y < len(rows) else ""
        if not line:
            empty_rows += 1
        elif len(line) < width:
            short_rows += 1
        for x in range(width):
            ch = line[x] if x < len(line) else TRANSPARENT
            if ch in NULL_CHARS:
                continue
            color = palette.get(ch)
            if color is None:
                unknown.add(ch)
                continue
            px[x, y] = color
            painted += 1

    stats = {
        "width": width,
        "height": height,
        "rows": len(rows),
        "short_rows": short_rows,
        "empty_rows": empty_rows,
        "painted": painted,
        "unknown": sorted(unknown)[:8],
        "colors": len(palette),
    }
    return img, stats


# 皮肤必须画到的区域，用来判断"是不是一张空图"
SKIN_CHECK_BOXES = {
    "头-前脸": (8, 8, 8, 8),
    "头-后脑": (24, 8, 8, 8),
    "身体-正面": (20, 20, 8, 12),
    "右臂-正面": (44, 20, 4, 12),
    "左臂-正面": (36, 52, 4, 12),
    "右腿-正面": (4, 20, 4, 12),
    "左腿-正面": (20, 52, 4, 12),
}


def coverage(img: Image.Image, box: tuple[int, int, int, int]) -> float:
    """区域内非透明像素占比。"""
    x0, y0, w, h = box
    total = w * h
    if total <= 0:
        return 0.0
    px = img.load()
    filled = 0
    for y in range(y0, y0 + h):
        if y >= img.height:
            continue
        for x in range(x0, x0 + w):
            if x >= img.width:
                continue
            if px[x, y][3] > 0:
                filled += 1
    return filled / total


def missing_areas(img: Image.Image, threshold: float = 0.35) -> list[str]:
    """返回没画到的必需区域名称。"""
    return [name for name, box in SKIN_CHECK_BOXES.items() if coverage(img, box) < threshold]
