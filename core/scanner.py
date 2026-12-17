"""扫描整合包/资源包/地图/世界模板，提取所有可翻译文本并记录回写位置。

覆盖：
- Java: assets/*/lang/en_us.json|lang、Patchouli 手册、进度、FTB 任务 lang、mods.toml、fabric.mod.json、pack.mcmeta、level.dat
- Bedrock: texts/en_US.lang、manifest.json、ui/*.json、dialogue/*.json、level.dat、levelname.txt
- 地图 / 世界模板（.mcworld / .mctemplate）: 世界名、模板清单、内嵌资源包语言文件、任务/进度文本
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .nbt import TAG_STRING, load_nbt
from .util import new_id, read_text, safe_rel

TEXT_EXT = {".json", ".lang", ".txt", ".snbt", ".toml", ".mcmeta", ".properties"}

LANG_JSON_RE = re.compile(r"(^|/)assets/[^/]+/lang/(en_us|en_gb)\.json$", re.I)
LANG_FILE_RE = re.compile(r"(^|/)(texts/)?(en_us|en_gb)\.lang$", re.I)
PATCHOULI_RE = re.compile(r"(^|/)patchouli_books/.+/en_us/.+\.json$", re.I)
PATCHOULI_BOOK_RE = re.compile(r"(^|/)patchouli_books/.+/book\.json$", re.I)
ADVANCEMENT_RE = re.compile(r"(^|/)data/.+/advancements/.+\.json$", re.I)
FTB_LANG_RE = re.compile(r"(^|/)ftbquests/.+/lang/en_us\.snbt$", re.I)
BEDROCK_UI_RE = re.compile(r"(^|/)ui/.+\.json$", re.I)
BEDROCK_DIALOGUE_RE = re.compile(r"(^|/)dialogue/.+\.json$", re.I)
SPLASH_JSON_RE = re.compile(r"(^|/)splashes\.json$", re.I)
SPLASH_TXT_RE = re.compile(r"(^|/)splashes\.txt$", re.I)
MANIFEST_RE = re.compile(r"(^|/)manifest\.json$", re.I)

JSON_TEXT_KEYS = {
    "text", "title", "subtitle", "description", "landing_text", "name",
    "extra_text", "header", "footer", "label", "hover_text", "button_text",
    "message", "tooltip", "prompt", "content", "displayName", "display_name",
}
BAD_VALUE_PREFIX = ("#", "$", "%", "minecraft:", "textures/", "sounds/", "entity.", "item.", "block.")

RESOURCE_LOC_RE = re.compile(r"^[a-z0-9_.\-]+:[a-z0-9_./\-]+$")
URL_RE = re.compile(r"^(https?://|www\.|mailto:)", re.I)
# manifest 里的 name / description 允许直接写本地化键名（如 pack.name），这种不能翻
LANG_KEY_RE = re.compile(r"[a-z0-9_]{1,40}(\.[a-z0-9_]{1,40}){1,4}")

# 世界模板（.mctemplate）与地图（.mcworld）本质都是 zip，只是清单和用途不同
WORLD_EXTS = {".mcworld", ".mctemplate"}


@dataclass
class Entry:
    id: str
    fid: str
    path: object
    src: str
    dst: str = ""
    status: str = "pending"   # pending / done / skipped / failed / edited
    note: str = ""
    kind: str = "text"

    def to_dict(self) -> dict:
        return {
            "id": self.id, "fid": self.fid, "path": self.path, "src": self.src,
            "dst": self.dst, "status": self.status, "note": self.note, "kind": self.kind,
        }


@dataclass
class FileTask:
    id: str
    src: str
    out: str
    fmt: str
    note: str = ""
    entries: list[Entry] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "src": self.src, "out": self.out, "fmt": self.fmt,
            "note": self.note, "count": len(self.entries),
        }


@dataclass
class ScanResult:
    files: list[FileTask]
    warnings: list[str]
    edition: str
    kind: str
    name: str
    meta: dict

    @property
    def entries(self) -> list[Entry]:
        return [e for f in self.files for e in f.entries]


def is_translatable(s: str) -> bool:
    t = s.strip()
    if not t:
        return False
    if len(t) > 6000:
        return False
    if not re.search(r"[A-Za-z\u4e00-\u9fff]", t):
        return False
    if t.lower() in ("true", "false", "null"):
        return False
    if RESOURCE_LOC_RE.match(t) or URL_RE.match(t):
        return False
    if re.fullmatch(r"[a-z0-9_]+(\.[a-z0-9_]+){2,}", t):
        return False
    if re.fullmatch(r"[§0-9a-fk-orA-FK-OR\s]+", t):
        return False
    return True


def _looks_like_lang_key(s: str) -> bool:
    """pack.name / world_template.description 这类是本地化键名，翻译了反而会显示成键名。"""
    t = s.strip()
    return " " not in t and bool(LANG_KEY_RE.fullmatch(t)) and "." in t


class Scanner:
    def __init__(self, root: Path, archive: Path):
        self.root = root
        self.archive = archive
        self.files: list[FileTask] = []
        self.warnings: list[str] = []
        self.seen: set[str] = set()
        self.meta: dict = {}
        self.skipped = 0

    # ------------------------------------------------------------ helpers
    def _new_file(self, src: str, out: str, fmt: str, note: str = "") -> FileTask:
        ft = FileTask(new_id("f_"), src, out, fmt, note)
        self.files.append(ft)
        return ft

    def _add(self, ft: FileTask, path, text: str, force: bool = False, kind: str = "text") -> None:
        if not force and not is_translatable(text):
            self.skipped += 1
            return
        ft.entries.append(Entry(new_id("e_"), ft.id, path, text, "", "pending", "", kind))

    # ------------------------------------------------------------ entry
    def run(self) -> ScanResult:
        paths = [p for p in self.root.rglob("*") if p.is_file()]
        paths.sort(key=lambda p: p.as_posix())

        self._detect_structure(paths)

        for p in paths:
            rel = safe_rel(p.relative_to(self.root).as_posix())
            low = rel.lower()
            try:
                if LANG_JSON_RE.search(rel):
                    self._scan_lang_json(p, rel)
                elif LANG_FILE_RE.search(rel):
                    self._scan_lang_file(p, rel)
                elif PATCHOULI_RE.search(rel):
                    self._scan_patchouli(p, rel)
                elif PATCHOULI_BOOK_RE.search(rel):
                    self._scan_json_texts(p, rel, inplace=True, note="Patchouli 书本元数据",
                                          keys={"name", "landing_text"})
                elif ADVANCEMENT_RE.search(rel):
                    self._scan_advancement(p, rel)
                elif FTB_LANG_RE.search(rel):
                    self._scan_ftb_lang(p, rel)
                elif low.endswith("/manifest.json") or low == "manifest.json":
                    if rel.count("/") <= 2:
                        self._scan_manifest(p, rel)
                elif low.endswith("pack.mcmeta"):
                    self._scan_mcmeta(p, rel)
                elif low.endswith(("mods.toml", "neoforge.mods.toml")):
                    self._scan_mods_toml(p, rel)
                elif low.endswith("fabric.mod.json") or low.endswith("quilt.mod.json"):
                    self._scan_fabric(p, rel)
                elif low.endswith("level.dat"):
                    if rel.count("/") <= 2:
                        self._scan_level_dat(p, rel)
                elif low.endswith("levelname.txt"):
                    self._scan_txt(p, rel)
                elif SPLASH_JSON_RE.search(rel):
                    self._scan_splashes_json(p, rel)
                elif SPLASH_TXT_RE.search(rel):
                    self._scan_lines(p, rel, "启动标语")
                elif BEDROCK_UI_RE.search(rel):
                    self._scan_json_texts(p, rel, inplace=True, note="Bedrock UI 文本",
                                          keys={"text", "hover_text", "title", "label", "button_text", "message"})
                elif BEDROCK_DIALOGUE_RE.search(rel):
                    self._scan_json_texts(p, rel, inplace=True, note="Bedrock 对话文本",
                                          keys={"text", "title"})
                elif low.endswith(".json") and "assets/" in low and "/lang/" not in low:
                    pass
            except Exception as exc:  # 单个文件失败不影响整体
                self.warnings.append(f"解析失败：{rel}（{exc}）")

        self._collect_warnings(paths)
        self.meta["skipped"] = self.skipped
        edition, kind, name = self._classify()
        if self.archive.suffix.lower() == ".mctemplate":
            if not self.meta.get("has_manifest"):
                self.warnings.append(
                    "这个 .mctemplate 里没有 manifest.json，游戏可能无法识别为世界模板；"
                    "译文仍会写入包内语言文件。"
                )
            if not self.meta.get("has_level"):
                self.warnings.append(
                    "没有找到 level.dat，可能不是完整的世界模板；世界名将无法改写。"
                )
        return ScanResult(self.files, self.warnings, edition, kind, name, self.meta)

    # ------------------------------------------------------------ structure
    def _detect_structure(self, paths: list[Path]) -> None:
        rels = [safe_rel(p.relative_to(self.root).as_posix()) for p in paths]
        self.meta["has_manifest"] = any(r.endswith("manifest.json") for r in rels)
        self.meta["has_mcmeta"] = any(r.endswith("pack.mcmeta") for r in rels)
        self.meta["has_level"] = any(r.endswith("level.dat") for r in rels)
        self.meta["region_files"] = sum(1 for r in rels if r.lower().endswith((".mca", ".mcr")))
        self.meta["has_assets"] = any(r.lower().startswith("assets/") or "/assets/" in r.lower() for r in rels)
        self.meta["has_data"] = any(r.lower().startswith("data/") or "/data/" in r.lower() for r in rels)
        self.meta["leveldb"] = any(r.lower().endswith((".ldb", ".sst")) for r in rels) or any(
            r.endswith("db/CURRENT") for r in rels
        )
        self.meta["nested_archives"] = [
            r for r in rels if r.lower().endswith((".zip", ".jar", ".mcpack", ".mcfunctions"))
        ][:20]
        # 有人的压缩包外面多套了一层文件夹（zip -r 整个目录），游戏会因此认不出包
        tops = {r.split("/", 1)[0] for r in rels}
        self.meta["wrapped_root"] = False
        if len(tops) == 1 and not any("/" not in r for r in rels):
            top = next(iter(tops))
            inner = [r[len(top) + 1:] for r in rels if r.startswith(top + "/")]
            if any(r.endswith(("level.dat", "manifest.json", "world_icon.jpeg")) for r in inner):
                self.meta["wrapped_root"] = top

    def _classify(self) -> tuple[str, str, str]:
        ext = self.archive.suffix.lower()
        name = self.archive.stem
        # 清单名优先级：world_template 模块 > 根目录 manifest > 内嵌资源包 manifest
        best: tuple[int, str] | None = None
        for f in self.files:
            if not f.src.lower().endswith("manifest.json"):
                continue
            try:
                data = json.loads(read_text(self.root / f.src))
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            header = data.get("header") if isinstance(data.get("header"), dict) else {}
            hname = header.get("name")
            if not isinstance(hname, str) or not hname.strip() or _looks_like_lang_key(hname):
                continue
            is_template = any(
                isinstance(m, dict) and m.get("type") == "world_template"
                for m in (data.get("modules") or [])
            )
            prio = 0 if is_template else (1 if f.src.count("/") == 0 else 2)
            if best is None or prio < best[0]:
                best = (prio, hname.strip())
        if best:
            name = best[1]
        # 用世界名 / 模组显示名替换文件名，任务列表更好认
        for f in self.files:
            for e in f.entries:
                if e.kind != "name" or not e.src:
                    continue
                if f.src.lower().endswith("level.dat"):
                    # .mctemplate 的清单名就是模板名，比 LevelName 更适合当任务名
                    if not (ext == ".mctemplate" and best and best[0] == 0):
                        name = e.src
                elif f.src.lower().endswith("mods.toml") and "displayName" in str(e.path):
                    name = e.src
        if ext == ".mctemplate":
            return "bedrock", "template", name
        if ext == ".mcworld":
            return "bedrock", "world", name
        if ext == ".mcaddon":
            return "bedrock", "addon", name
        if ext == ".mcpack":
            return "bedrock", "pack", name
        if ext == ".jar":
            return "java", "mod", name
        if ext == ".mrpack":
            return "java", "modpack", name
        if self.meta.get("has_manifest"):
            return "bedrock", "pack", name
        if self.meta.get("has_level"):
            lev = next((p for p in self.root.rglob("level.dat")), None)
            doc = load_nbt(lev) if lev else None
            return (doc.edition if doc else "java"), "world", name
        return "java", ("resourcepack" if self.meta.get("has_assets") else "datapack"), name

    def _collect_warnings(self, paths: list[Path]) -> None:
        if self.meta.get("wrapped_root"):
            self.warnings.append(
                f"压缩包里多套了一层「{self.meta['wrapped_root']}/」文件夹。"
                "打包时会以该文件夹为根，输出结构才是游戏能识别的。"
            )
        if self.meta.get("region_files"):
            self.warnings.append(
                f"检测到 {self.meta['region_files']} 个区域文件（.mca）。告示牌、成书正文存储在其中，"
                "本版本不会改写区域文件，避免损坏存档；请在世界内手动处理这部分。"
            )
        if self.meta.get("leveldb"):
            self.warnings.append(
                "检测到 Bedrock LevelDB 数据库（db/）。游戏会把告示牌/书本写入数据库，"
                "直接改写有损坏存档风险，本版本不处理。"
            )
        if self.meta.get("nested_archives"):
            self.warnings.append(
                "包内含嵌套压缩包，未自动解包：" + "、".join(self.meta["nested_archives"][:5])
            )

    # ------------------------------------------------------------ scanners
    def _scan_lang_json(self, p: Path, rel: str) -> None:
        # 同目录同时有 en_us 与 en_gb 时只翻 en_us，避免两份写同一个 zh_cn.json 互相覆盖
        if re.search(r"en_gb\.json$", rel, re.I):
            try:
                if any(x.name.lower() == "en_us.json" for x in p.parent.iterdir() if x.is_file()):
                    return
            except OSError:
                pass
        try:
            data = json.loads(read_text(p))
        except Exception as exc:
            self.warnings.append(f"语言文件 JSON 解析失败：{rel}（{exc}）")
            return
        if not isinstance(data, dict):
            return
        out = re.sub(r"(^|/)(en_us|en_gb)\.json$", lambda m: m.group(1) + "zh_cn.json", rel, flags=re.I)
        ft = self._new_file(rel, out, "json_lang", "Java 语言文件")
        for k, v in data.items():
            if isinstance(v, str):
                self._add(ft, k, v)
            elif isinstance(v, list) and all(isinstance(x, str) for x in v):
                for i, s in enumerate(v):
                    self._add(ft, [k, i], s)

    def _scan_lang_file(self, p: Path, rel: str) -> None:
        if re.search(r"en_gb\.lang$", rel, re.I):
            try:
                if any(x.name.lower() == "en_us.lang" for x in p.parent.iterdir() if x.is_file()):
                    return
            except OSError:
                pass
        text = read_text(p)
        is_bedrock = "/texts/" in ("/" + rel) or rel.lower().startswith("texts/")
        out = re.sub(r"(^|/)(en_us|en_gb)\.lang$",
                     lambda m: m.group(1) + ("zh_CN.lang" if is_bedrock else "zh_cn.lang"),
                     rel, flags=re.I)
        ft = self._new_file(rel, out, "lang", "Bedrock 语言文件" if is_bedrock else "语言文件")
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith("#") or s.startswith("//"):
                continue
            if "=" not in s:
                continue
            key, val = s.split("=", 1)
            key = key.strip()
            if not key:
                continue
            self._add(ft, key, val)

    def _scan_patchouli(self, p: Path, rel: str) -> None:
        try:
            data = json.loads(read_text(p))
        except Exception:
            return
        out = re.sub(r"/en_us/", "/zh_cn/", rel, flags=re.I)
        ft = self._new_file(rel, out, "json_paths", "Patchouli 手册")
        for path, value in _walk_json(data):
            key = str(path[-1]) if path else ""
            if key not in JSON_TEXT_KEYS:
                continue
            if isinstance(value, str):
                if key == "name" and ":" in value:
                    continue
                self._add(ft, path, value)
            elif isinstance(value, list):
                for i, s in enumerate(value):
                    if isinstance(s, str):
                        self._add(ft, path + [i], s)

    def _scan_advancement(self, p: Path, rel: str) -> None:
        try:
            data = json.loads(read_text(p))
        except Exception:
            return
        display = data.get("display")
        if not isinstance(display, dict):
            return
        ft = self._new_file(rel, rel, "json_paths", "进度文本（原地翻译）")
        for key in ("title", "description"):
            node = display.get(key)
            self._add_component(ft, ["display", key], node)

    def _add_component(self, ft: FileTask, path: list, node) -> None:
        if isinstance(node, str):
            self._add(ft, path, node)
        elif isinstance(node, dict):
            if isinstance(node.get("text"), str):
                self._add(ft, path + ["text"], node["text"])
            for i, extra in enumerate(node.get("extra") or []):
                self._add_component(ft, path + ["extra", i], extra)
        elif isinstance(node, list):
            for i, item in enumerate(node):
                self._add_component(ft, path + [i], item)

    def _scan_ftb_lang(self, p: Path, rel: str) -> None:
        text = read_text(p)
        out = re.sub(r"/en_us\.snbt$", "/zh_cn.snbt", rel, flags=re.I)
        ft = self._new_file(rel, out, "snbt_lang", "FTB 任务语言文件")
        for idx, line in enumerate(text.splitlines()):
            m = re.match(r'^(\s*)([A-Za-z0-9_.\-]+):\s*"(.*)"\s*,?\s*$', line)
            if not m:
                continue
            val = m.group(3).replace('\\"', '"')
            self._add(ft, idx, val)

    def _scan_manifest(self, p: Path, rel: str) -> None:
        try:
            data = json.loads(read_text(p))
        except Exception:
            return
        ft = self._new_file(rel, rel, "json_paths", "Bedrock manifest")
        header = data.get("header") or {}
        hname = header.get("name")
        if isinstance(hname, str) and not _looks_like_lang_key(hname):
            self._add(ft, ["header", "name"], hname, force=True, kind="name")
        hdesc = header.get("description")
        if isinstance(hdesc, str) and not _looks_like_lang_key(hdesc):
            self._add(ft, ["header", "description"], hdesc)
        for i, mod in enumerate(data.get("modules") or []):
            if isinstance(mod, dict) and isinstance(mod.get("description"), str):
                if _looks_like_lang_key(mod["description"]):
                    continue
                self._add(ft, ["modules", i, "description"], mod["description"])

    def _scan_mcmeta(self, p: Path, rel: str) -> None:
        try:
            data = json.loads(read_text(p))
        except Exception:
            return
        pack = data.get("pack") or {}
        desc = pack.get("description")
        ft = self._new_file(rel, rel, "json_paths", "资源包描述")
        self._add_component(ft, ["pack", "description"], desc)

    def _scan_mods_toml(self, p: Path, rel: str) -> None:
        text = read_text(p)
        ft = self._new_file(rel, rel, "toml", "模组元数据")
        for m in re.finditer(r'(?m)^\s*displayName\s*=\s*"((?:[^"\\]|\\.)*)"', text):
            self._add(ft, [m.start(), "displayName"], m.group(1), force=True, kind="name")
        for m in re.finditer(r"(?ms)^\s*description\s*=\s*('''|\")(.*?)\1", text):
            body = m.group(2)
            if body.strip():
                self._add(ft, [m.start(), "description"], body)

    def _scan_fabric(self, p: Path, rel: str) -> None:
        try:
            data = json.loads(read_text(p))
        except Exception:
            return
        ft = self._new_file(rel, rel, "json_paths", "模组元数据")
        for key in ("name", "description"):
            if isinstance(data.get(key), str):
                self._add(ft, [key], data[key], force=(key == "name"), kind="name" if key == "name" else "text")

    def _scan_json_texts(self, p: Path, rel: str, inplace: bool, note: str, keys=None) -> None:
        allowed = keys or JSON_TEXT_KEYS
        try:
            data = json.loads(read_text(p))
        except Exception:
            return
        ft = self._new_file(rel, rel, "json_paths", note)
        for path, value in _walk_json(data):
            key = str(path[-1]) if path else ""
            if key not in allowed or not isinstance(value, str):
                continue
            v = value.strip()
            if not v or v.startswith(BAD_VALUE_PREFIX):
                continue
            self._add(ft, path, value)

    def _scan_splashes_json(self, p: Path, rel: str) -> None:
        try:
            data = json.loads(read_text(p))
        except Exception:
            return
        ft = self._new_file(rel, rel, "json_paths", "启动标语")
        arr = data if isinstance(data, list) else (data.get("splashes") if isinstance(data, dict) else None)
        if isinstance(arr, list):
            for i, s in enumerate(arr):
                if isinstance(s, str):
                    self._add(ft, ["splashes", i] if isinstance(data, dict) else [i], s)

    def _scan_lines(self, p: Path, rel: str, note: str) -> None:
        text = read_text(p)
        lines = text.splitlines()
        if not lines or any(len(x) > 500 for x in lines):
            return
        ft = self._new_file(rel, rel, "lines", note)
        for idx, line in enumerate(lines):
            if line.strip():
                self._add(ft, idx, line)

    def _scan_level_dat(self, p: Path, rel: str) -> None:
        doc = load_nbt(p)
        if not doc:
            return
        label = "世界模板" if self.archive.suffix.lower() == ".mctemplate" else "地图"
        ft = self._new_file(rel, rel, "nbt", f"{doc.edition} {label} level.dat")
        if doc.edition == "java":
            node = doc.get(["Data", "LevelName"])
            if node is not None and node.type == TAG_STRING:
                self._add(ft, ["Data", "LevelName"], node.value, force=True, kind="name")
        else:
            node = doc.get(["LevelName"])
            if node is not None and node.type == TAG_STRING:
                self._add(ft, ["LevelName"], node.value, force=True, kind="name")

    def _scan_txt(self, p: Path, rel: str) -> None:
        text = read_text(p).strip("\x00\r\n")
        if not text or len(text) > 200:
            return
        ft = self._new_file(rel, rel, "txt", "世界名称")
        self._add(ft, "whole", text, force=True, kind="name")


def _walk_json(obj, path=None, depth=0):
    """遍历 JSON，产出 (路径, 值)。只下钻到合理深度，避免把贴图引用当文本。"""
    path = path or []
    if depth > 8:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("__comment", "comment", "type", "id", "icon", "parent", "conditions", "rewards", "criteria"):
                continue
            yield from _walk_json(v, path + [k], depth + 1)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_json(v, path + [i], depth + 1)
    else:
        yield path, obj


# ---------------------------------------------------------------- 回写
def write_translations(files: list[FileTask], root: Path, errors: list[str] | None = None) -> list[str]:
    """把译文写回工作目录。返回产生的文件列表。

    单个文件写失败不会中断整包：传入 errors 列表时记录下来，最后统一提示。
    """
    written: list[str] = []
    for ft in files:
        entries = [e for e in ft.entries if e.status in ("done", "edited") or (e.dst and e.status != "failed")]
        if not entries and ft.fmt in ("json_lang", "lang", "snbt_lang"):
            continue
        src = root / ft.src
        out = root / ft.out
        if not src.exists():
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            if ft.fmt in ("json_lang", "json_paths"):
                data = json.loads(read_text(src))
                if ft.fmt == "json_lang" and out.exists() and out != src:
                    try:
                        old = json.loads(read_text(out))
                        if isinstance(old, dict):
                            data = {**data, **old}
                    except Exception:
                        pass
                for e in entries:
                    if not e.dst:
                        continue
                    _set_json(data, e.path, e.dst)
                out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            elif ft.fmt == "lang":
                _write_lang(src, out, {e.path: e.dst for e in entries if e.dst})
            elif ft.fmt == "snbt_lang":
                _write_snbt(src, out, {e.path: e.dst for e in entries if e.dst})
            elif ft.fmt == "toml":
                _write_toml(src, out, entries)
            elif ft.fmt == "nbt":
                if out != src:
                    out.write_bytes(src.read_bytes())
                doc = load_nbt(out)
                if doc:
                    for e in entries:
                        if e.dst:
                            doc.set_string(e.path, e.dst)
                    doc.save()
            elif ft.fmt == "lines":
                lines = read_text(src).splitlines()
                for e in entries:
                    if e.dst and isinstance(e.path, int) and 0 <= e.path < len(lines):
                        lines[e.path] = e.dst
                out.write_text("\n".join(lines) + "\n", encoding="utf-8")
            elif ft.fmt == "txt":
                e = next((x for x in entries if x.dst), None)
                if e:
                    out.write_text(e.dst + "\n", encoding="utf-8")
            written.append(ft.out)
        except Exception as exc:
            if errors is not None:
                errors.append(f"{ft.out}：{exc}")
                continue
            raise RuntimeError(f"写入 {ft.out} 失败：{exc}") from exc
    return written


def _set_json(data, path, value: str) -> None:
    if isinstance(path, str):
        data[path] = value
        return
    if isinstance(path, int):
        data[path] = value
        return
    cur = data
    for key in path[:-1]:
        cur = cur[key]
    cur[path[-1]] = value


def _write_lang(src: Path, out: Path, mapping: dict) -> None:
    lines = read_text(src).splitlines()
    old = {}
    if out.exists() and out != src:
        try:
            for line in read_text(out).splitlines():
                if "=" in line and not line.lstrip().startswith(("#", "//")):
                    k, v = line.split("=", 1)
                    old[k.strip()] = v
        except Exception:
            pass
    result, seen = [], set()
    for line in lines:
        s = line.strip()
        if s and not s.startswith("#") and not s.startswith("//") and "=" in s:
            key = s.split("=", 1)[0].strip()
            seen.add(key)
            if key in mapping and mapping[key]:
                indent = line[: len(line) - len(line.lstrip())]
                val = mapping[key].replace("\r", " ").replace("\n", " ")
                result.append(f"{indent}{key}={val}")
                continue
            if key in old and old[key]:
                indent = line[: len(line) - len(line.lstrip())]
                result.append(f"{indent}{key}={old[key]}")
                continue
        result.append(line)
    for k, v in old.items():
        if k not in seen:
            result.append(f"{k}={v}")
    out.write_text("\n".join(result) + "\n", encoding="utf-8")


def _write_snbt(src: Path, out: Path, mapping: dict) -> None:
    lines = read_text(src).splitlines()
    result = []
    for idx, line in enumerate(lines):
        m = re.match(r'^(\s*)([A-Za-z0-9_.\-]+):\s*"(.*)"(\s*,?\s*)$', line)
        if m and idx in mapping and mapping[idx]:
            val = mapping[idx].replace("\r", " ").replace("\n", " ").replace("\\", "\\\\").replace('"', '\\"')
            result.append(f'{m.group(1)}{m.group(2)}: "{val}"{m.group(4)}')
        else:
            result.append(line)
    out.write_text("\n".join(result) + "\n", encoding="utf-8")


def _write_toml(src: Path, out: Path, entries: list[Entry]) -> None:
    text = read_text(src)
    # 从后往前替换，避免偏移错乱
    ordered = sorted(entries, key=lambda e: e.path[0], reverse=True)
    for e in ordered:
        if not e.dst:
            continue
        start, key = e.path
        tail = text[start:]
        if key == "displayName":
            m = re.match(r'(\s*displayName\s*=\s*")((?:[^"\\]|\\.)*)(")', tail)
            if m:
                val = (e.dst.replace("\\", "\\\\").replace('"', '\\"')
                       .replace("\r", "").replace("\n", "\\n"))
                text = text[:start] + m.group(1) + val + m.group(3) + tail[m.end():]
        else:
            m = re.match(r"(\s*description\s*=\s*)('''|\")(.*?)\2", tail, flags=re.S)
            if m:
                quote = m.group(2)
                if quote == '"':
                    val = (e.dst.replace("\\", "\\\\").replace('"', '\\"')
                           .replace("\r", "").replace("\n", "\\n"))
                else:
                    # 多行字面量 ''': 不能出现三个连续单引号，结尾也不能紧贴引号
                    val = e.dst.replace("'''", "''")
                    if val.endswith("'"):
                        val += "\n"
                text = text[:start] + m.group(1) + quote + val + quote + tail[m.end():]
    out.write_text(text, encoding="utf-8")
