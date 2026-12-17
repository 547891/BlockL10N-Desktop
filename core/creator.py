"""AI 创作工坊：生成资源包 / 行为包 / 数据包 / 模组工程，并支持手动改代码与素材。"""
from __future__ import annotations

import json
import mimetypes
import re
import shutil
import threading
import time
import traceback
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from PIL import Image

from .ai import AIClient, AIError, extract_json
from .config import get_settings
from . import plan as planmod
from .util import (
    PROJECTS_DIR, build_zip_from_dir, copy_tree_plain as util_copy_tree_plain,
    new_id, now_ts, rmtree_force as util_rmtree_force, read_json, read_text,
    resolve_child, safe_name, write_json,
)

def _ver_tuple(s) -> tuple[int, int, int]:
    m = re.match(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?", str(s or "").strip())
    if not m:
        return (0, 0, 0)
    return tuple(int(x or 0) for x in m.groups())


def _parse_pack_format(v, default=34):
    """格式号可能是整数，也可能是 1.21.9+ 的 69.0 / 97.1 这类主.次版本号。"""
    if v is None or v == "":
        return default
    try:
        f = float(str(v).strip())
    except (TypeError, ValueError):
        return default
    if f <= 0:
        return default
    return int(f) if f.is_integer() else round(f, 3)


def _pack_fmt_note(meta: dict) -> str:
    """1.21.9 起 pack.mcmeta 已改用 min_format / max_format。"""
    if meta.get("kind") not in ("java_resourcepack", "java_datapack"):
        return ""
    if _ver_tuple(meta.get("mc_version")) < (1, 21, 9):
        return ""
    fmt = meta.get("pack_format")
    return (
        f"；Minecraft 1.21.9 起 pack.mcmeta 不再使用 pack_format 字段，"
        f"改用 min_format 与 max_format，两个字段都填 {fmt}（不要写 pack_format）"
    )


def _num(v):
    """把 AI 偶尔写成字符串的数字/数字数组转回 JSON 数字；转不了原样返回。"""
    if isinstance(v, str) and re.fullmatch(r"\d+(?:\.\d+)?", v.strip()):
        s = v.strip()
        return float(s) if "." in s else int(s)
    return v


def _num_list(v):
    if isinstance(v, list):
        return [_num(x) for x in v]
    return _num(v)


def _normalize_generated_text(rel: str, body: str) -> str:
    """修正 AI 生成 JSON 里的常见类型错误，避免游戏加载时解析失败。"""
    name = Path(rel).name.lower()
    if name not in ("pack.mcmeta", "manifest.json", "fabric.mod.json"):
        return body
    try:
        data = json.loads(body)
    except Exception:  # noqa: BLE001
        return body
    if not isinstance(data, dict):
        return body
    changed = False
    if name == "pack.mcmeta":
        pack = data.get("pack")
        if isinstance(pack, dict):
            for k in ("pack_format", "min_format", "max_format"):
                if k in pack:
                    nv = _num(pack[k])
                    if nv is not pack[k]:
                        pack[k] = nv
                        changed = True
    elif name == "manifest.json":
        for k in ("format_version",):
            if k in data:
                nv = _num(data[k])
                if nv is not data[k]:
                    data[k] = nv
                    changed = True
        header = data.get("header")
        if isinstance(header, dict):
            for k in ("version", "min_engine_version"):
                if k in header:
                    nv = _num_list(header[k])
                    if nv is not header[k]:
                        header[k] = nv
                        changed = True
        mods = data.get("modules")
        if isinstance(mods, list):
            for m in mods:
                if isinstance(m, dict) and "version" in m:
                    nv = _num_list(m["version"])
                    if nv is not m["version"]:
                        m["version"] = nv
                        changed = True
    elif name == "fabric.mod.json":
        if "schemaVersion" in data:
            nv = _num(data["schemaVersion"])
            if nv is not data["schemaVersion"]:
                data["schemaVersion"] = nv
                changed = True
        dep = data.get("depends")
        if not isinstance(dep, dict):
            dep = {}
            data["depends"] = dep
            changed = True
        if "fabric-api" not in dep:
            # 纯数据模组依赖 Fabric API 的 resource loader 才会加载 data/ 数据包
            dep["fabric-api"] = "*"
            changed = True
    if changed:
        return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    return body


KINDS = {
    "java_resourcepack": {"label": "Java 资源包", "edition": "java", "ext": ".zip"},
    "java_datapack": {"label": "Java 数据包", "edition": "java", "ext": ".zip"},
    "java_mod": {"label": "Java 模组", "edition": "java", "ext": ".zip"},
    "bedrock_resourcepack": {"label": "基岩版资源包", "edition": "bedrock", "ext": ".mcpack"},
    "bedrock_behaviorpack": {"label": "基岩版行为包", "edition": "bedrock", "ext": ".mcpack"},
    "bedrock_addon": {"label": "基岩版附加包", "edition": "bedrock", "ext": ".mcaddon"},
}

SPECS = {
    "java_resourcepack": """生成一个完整的 Java 版资源包：
- pack.mcmeta（pack_format 使用用户给定值，description 为中文）
- assets/minecraft/textures/... 贴图（不要输出 PNG，写入 assets_needed，由画师逐像素绘制）
- assets/minecraft/models/... 与 blockstates（如涉及方块/物品）
- assets/minecraft/lang/zh_cn.json 与 en_us.json，覆盖所有自定义名称
- 可选：assets/minecraft/sounds.json、font/、gui/""",
    "java_datapack": """生成一个完整的 Java 版数据包：
- pack.mcmeta（pack_format 使用用户给定值）
- data/<namespace>/{F}/*.mcfunction、{A}/、{R}/、{L}/、{T}/
- 所有函数都要能被 #minecraft:load 或 #minecraft:tick 合理触发，或在 README 中说明
- 中文提示文本放在 data/<namespace>/{A}/ 或 tellraw 中""",
    "java_mod": """生成一个 Fabric 纯数据模组。这是硬性要求：产物会被直接打包成 .jar 丢进 mods 文件夹运行，工程里绝不允许出现 .java 文件、build.gradle、settings.gradle、gradle.properties 或 entrypoints。

【必须 · 纯数据 Fabric 模组】所有功能都用数据包能力实现（mcfunction 函数、进度触发、配方、战利品表、标签、tellraw/title、effect/scoreboard 命令）：
- fabric.mod.json 放在工程根目录（schemaVersion 1、id、version、depends 写 minecraft、fabricloader 与 fabric-api，不要 entrypoints）
- data/<namespace>/{F}/*.mcfunction；data/<namespace>/{T}/load.json 与 tick.json 把主函数挂到加载/每刻
- 涉及配方/战利品/进度就放 data/<namespace>/{R}/、{L}/、{A}/
- 需要新方块/物品/实体的效果时，用数据手段模拟：进度触发（advancement）+ mcfunction 给效果/发 tellraw；不要声明 Java 类
- README.md 写明：需要先安装 Fabric API，再把 .jar 放进 mods 文件夹
- 不要生成 .jar 二进制内容，只给文本文件""",
    "bedrock_resourcepack": """生成一个完整的基岩版资源包：
- manifest.json（header 与 modules 的 uuid 用真实 UUID v4，modules.type = "resources"，format_version 2）
- pack_icon.png 写入 assets_needed
- textures/、texts/zh_CN.lang 与 texts/en_US.lang
- 如有 UI 修改，放 ui/*.json 且键名合法""",
    "bedrock_behaviorpack": """生成一个完整的基岩版行为包：
- manifest.json（modules.type = "data"，uuid 用真实 UUID v4）
- entities/、items/、blocks/、recipes/、functions/ 按需生成，JSON 必须符合基岩版格式
- texts/zh_CN.lang 与 texts/en_US.lang 覆盖所有自定义名称
- 不生成 scripts（避免依赖未声明的模块）""",
    "bedrock_addon": """生成一个完整的基岩版附加包，包含资源包和行为包两个子包：
- RP/manifest.json（resources）、RP/textures/、RP/texts/*.lang
- BP/manifest.json（data）、BP/entities/、BP/items/、BP/recipes/、BP/texts/*.lang
- 两个 manifest 的 header.uuid 不同，BP 通过 dependencies 依赖 RP 的 header.uuid
- 根目录 README.md 说明导入方式""",
}


def _spec_for(meta: dict) -> str:
    spec = SPECS[meta["kind"]]
    ver = _ver_tuple(meta.get("mc_version"))
    if meta.get("kind") in ("java_resourcepack", "java_datapack") and ver >= (1, 21, 9):
        spec = spec.replace(
            "pack.mcmeta（pack_format 使用用户给定值",
            "pack.mcmeta（min_format 与 max_format 均填用户给定值",
        )
    if "{" in spec:
        modern = ver >= (1, 21, 0)
        mapping = {
            "F": "function" if modern else "functions",
            "A": "advancement" if modern else "advancements",
            "R": "recipe" if modern else "recipes",
            "L": "loot_table" if modern else "loot_tables",
            "T": ("tags/function" if modern else "tags/functions"),
        }
        for k, v in mapping.items():
            spec = spec.replace("{" + k + "}", v)
    return spec

JAVA_MOD_SPECS = {
    "fabric": """Fabric 纯数据工程要求（硬性）：
- fabric.mod.json 必须在工程根目录，depends 写 minecraft、fabricloader 与 fabric-api，无 entrypoints
- 工程里不能出现 .java、build.gradle、settings.gradle、gradle.properties，否则无法打成可运行的 .jar""",
    "forge": """Forge 工程要求：
- build.gradle 使用 ForgeGradle（net.minecraftforge.gradle），forge 版本与 Minecraft 版本匹配
- src/main/resources/META-INF/mods.toml：modLoader="javafml"、loaderVersion、license、[[mods]]、[[dependencies]]
- 主类使用 @Mod 注解与 FMLJavaModLoadingContext""",
    "neoforge": """NeoForge 工程要求：
- build.gradle 使用 NeoForge 的 ModDevGradle（或官方推荐插件），版本与 Minecraft 版本匹配
- src/main/resources/META-INF/neoforge.mods.toml：modLoader="javafml"、loaderVersion、[[mods]]、[[dependencies]]
- 主类使用 @Mod 注解与 NeoForge 的初始化事件""",
}

SYSTEM_PROMPT = """你是「译方块」的 Minecraft 内容工程师，精通 Java 版与基岩版的资源包、数据包、行为包、Fabric 模组结构。
你只输出合法 JSON，不输出 Markdown 代码块，不输出解释。

输出结构：
{
  "project_name": "简短中文名",
  "summary": "一两句话说明做了什么、怎么用",
  "files": [{"path": "相对路径/文件名", "content": "完整文本内容"}],
  "assets_needed": [{"path": "贴图路径.png", "description": "画面描述", "width": 16, "height": 16}]
}

硬性要求：
1. 所有文件路径用 / 分隔、相对根目录、不能以 / 开头、不能含 ..
2. content 只能是文本；PNG/OGG 等二进制一律放入 assets_needed，由画师按描述逐像素画出来
3. JSON 文件必须能被标准 JSON 解析，不能有注释、尾逗号
4. 所有自定义物品/方块/实体都要有对应的语言键，并同时提供 zh_cn/zh_CN 与 en_us/en_US
5. 不要引用不存在的模组、贴图、模型或音效；引用了的贴图必须列入 assets_needed
6. 内容要完整可运行：给出全部必要文件，不要写“此处省略”
7. 文本内容默认中文，风格贴合《我的世界》
8. 单文件不超过 60KB，总文件数不超过 45 个；代码精炼但功能完整
9. 基岩版 JSON 的 format_version 使用稳定的 1.20.0 / 1.21.0，不要用实验性模块"""


def _dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


TEXTURE_SYSTEM = """你是 Minecraft 像素画师。只输出 JSON，不要 Markdown，不要解释。
结构：{"palette": {"0": "#RRGGBB", "1": "#RRGGBB"}, "canvas": ["一行像素", "下一行"]}
规则：
1. 一个字符就是一个像素，字符必须是 palette 的键，建议用 0-9 与 a-z
2. "." 表示透明，边缘一圈通常留透明
3. 每行长度必须等于画布宽度，行数必须等于画布高度，不能多也不能少
4. 调色板 3-8 色，同一物体用明暗两档表现体积
5. 图案要能一眼看出是什么，不要用随机噪点填满
"""


def paint_texture(cfg: dict, rel: str, description: str, width: int, height: int) -> Image.Image | None:
    """让模型逐像素画一张贴图。失败返回 None，由调用方兜底。

    每次调用新建客户端：requests.Session 不是线程安全的，贴图是并发画的。
    """
    from .pixels import clean_rows, parse_palette, render_canvas

    w = max(8, min(int(width or 16), 64))
    h = max(8, min(int(height or 16), 64))
    local = dict(cfg)
    local["timeout"] = min(int(cfg.get("timeout", 300) or 300), 120)
    client = AIClient(local)
    # 大画布的逐像素 JSON 输出很长（64×64 仅 canvas 就 4000+ 字符），
    # 固定 3000 token 会在半截被截断，导致大贴图两轮必挂
    max_tok = min(16000, 1200 + w * h * 2)
    attempts = 3 if w * h >= 1024 else 2
    note = ""
    for attempt in range(attempts):
        try:
            content = client.chat(
                [
                    {"role": "system", "content": TEXTURE_SYSTEM},
                    {"role": "user", "content": (
                        f"画布尺寸：宽 {w} 像素，高 {h} 像素。\n"
                        f"贴图路径：{rel}\n"
                        f"内容描述：{description or rel}\n"
                        f"{note}"
                        "请直接输出 JSON。"
                    )},
                ],
                json_mode=True,
                max_tokens=max_tok,
            )
        except Exception:
            if attempt == 0:
                note = "上一次请求失败了，请重新完整作画。\n"
                continue
            raise
        try:
            data = extract_json(content)
        except Exception as exc:  # 模型偶尔输出半截 JSON，重画一次再放弃
            if attempt == 0:
                note = f"上一版 JSON 不完整（{str(exc)[:60]}），请重新完整输出。\n"
                continue
            return None
        if not isinstance(data, dict):
            note = "上一版不是合法 JSON，请只输出 JSON。\n"
            continue
        palette = parse_palette(data.get("palette"))
        rows = clean_rows(data.get("canvas"))
        if not palette or not rows:
            note = "上一版缺少 palette 或 canvas，请补全后重画。\n"
            continue
        img, stats = render_canvas(rows, w, h, palette)
        if stats["painted"] < max(12, w * h // 8):
            note = (
                f"上一版只画了 {stats['painted']} 个像素、有 {stats['short_rows']} 行长度不对，"
                "请按画布尺寸重新完整作画，每行都要填满。\n"
            )
            continue
        return img
    return None


class ProjectManager:
    def __init__(self):
        self.lock = threading.RLock()
        self.states: dict[str, dict] = {}
        # 每个项目一把规划锁：后台拆解线程、用户聊天、手工保存不能并发写规划，
        # 否则后落盘的会把先落盘的整个覆盖掉
        self._plan_locks: dict[str, threading.Lock] = {}
        self._load_all()

    def _plan_lock(self, pid: str) -> threading.Lock:
        with self.lock:
            lk = self._plan_locks.get(pid)
            if lk is None:
                lk = threading.Lock()
                self._plan_locks[pid] = lk
            return lk

    def _dir(self, pid: str) -> Path:
        return PROJECTS_DIR / pid

    def _load_all(self) -> None:
        for d in PROJECTS_DIR.iterdir():
            pf = d / "project.json"
            if not pf.is_file():
                continue
            try:
                meta = read_json(pf, {})
                stage = meta.get("stage")
                if stage in ("building", "planning") or (not stage and meta.get("status") == "generating"):
                    meta["status"] = "error"
                    meta["stage"] = "error"
                    meta["error"] = "服务重启，任务中断"
                self.states[meta["id"]] = {"meta": meta, "cancel": threading.Event()}
            except Exception:
                continue

    def _alive(self, st: dict) -> bool:
        """项目是否仍在管理器里（删除后后台线程不能再把文件/元数据写回来）。"""
        return self.states.get(st["meta"]["id"]) is st

    def _persist(self, st: dict) -> None:
        if not self._alive(st):
            return
        write_json(self._dir(st["meta"]["id"]) / "project.json", st["meta"])

    def reload(self) -> None:
        """从磁盘重新载入（导入备份后用）。"""
        with self.lock:
            self.states.clear()
            self._load_all()

    def public(self, pid: str) -> dict:
        st = self.states.get(pid)
        if not st:
            raise KeyError("项目不存在")
        meta = dict(st["meta"])
        root = self._dir(pid) / "files"
        meta["files_count"] = sum(1 for p in root.rglob("*") if p.is_file()) if root.exists() else 0
        meta["output_name"] = Path(meta["output"]).name if meta.get("output") else None
        return meta

    def list_projects(self) -> list[dict]:
        return sorted(
            [self.public(pid) for pid in self.states],
            key=lambda x: x.get("created_at", 0), reverse=True,
        )

    def create(self, payload: dict) -> dict:
        kind = payload.get("kind")
        if kind not in KINDS:
            raise ValueError("未知的创作类型")
        prompt = (payload.get("prompt") or "").strip()
        if len(prompt) < 4:
            raise ValueError("请多写几句你想要的内容")
        pid = new_id("p_")
        root = self._dir(pid) / "files"
        root.mkdir(parents=True, exist_ok=True)
        name = (payload.get("name") or "").strip() or prompt[:16]
        meta = {
            "id": pid,
            "name": safe_name(name, "未命名项目"),
            "kind": kind,
            "edition": KINDS[kind]["edition"],
            "prompt": prompt,
            "mc_version": payload.get("mc_version") or ("1.21.1" if KINDS[kind]["edition"] == "java" else "1.21.0"),
            "pack_format": _parse_pack_format(payload.get("pack_format")),
            "framework": payload.get("framework") or "fabric",
            "status": "planning",
            "stage": "planning",
            "summary": "",
            "error": "",
            "created_at": now_ts(),
            "updated_at": now_ts(),
            "output": None,
            "plan": {
                "chat": [],
                "notes": [],
                "features": [],
                "blueprint": {"mod_id": "", "mod_name": name[:40], "version": "1.0.0", "summary": ""},
                "requires": [],
            },
            "versions": [],
            "current_version": 0,
            "log": [{"t": now_ts(), "msg": "正在拆解你的想法…", "level": "info"}],
        }
        defer = bool(payload.get("defer_plan"))
        if defer:
            meta["log"] = [{"t": now_ts(), "msg": "已创建项目，等待素材上传完成后开始拆解…", "level": "info"}]
        st = {"meta": meta, "cancel": threading.Event(), "plan_started": False}
        with self.lock:
            self.states[pid] = st
            self._persist(st)
        if not defer:
            self.begin_plan(pid)
        return self.public(pid)

    def begin_plan(self, pid: str) -> dict:
        """开始规划拆解（允许前端先建项目、上传完素材再触发，避免规划时看不到素材）。"""
        st = self.states.get(pid)
        if not st:
            raise KeyError("项目不存在")
        if st.get("plan_started"):
            return self.public(pid)
        st["plan_started"] = True
        meta = st["meta"]
        meta["log"] = [{"t": now_ts(), "msg": "正在拆解你的想法…", "level": "info"}]
        meta["status"] = "planning"
        meta["stage"] = "planning"
        self._persist(st)
        threading.Thread(target=self._plan_first, args=(pid,), daemon=True, name=f"plan-{pid}").start()
        return self.public(pid)

    # ------------------------------------------------------------ 规划模式
    def _plan_first(self, pid: str) -> None:
        st = self.states.get(pid)
        if not st:
            return
        meta = st["meta"]
        lk = self._plan_lock(pid)
        err = None
        result = None
        with lk:
            try:
                cfg = get_settings()
                if not cfg.get("api_key"):
                    raise AIError("尚未配置 API Key，请先到设置页填写")
                result = planmod.generate(cfg, meta, None, meta["prompt"], [],
                                          materials=self.materials(pid))
                if not self._alive(st):
                    return
                self._apply_plan(st, result, user_text=meta["prompt"], agent=True)
            except Exception as exc:  # noqa: BLE001
                if not self._alive(st):
                    return
                err = exc
        # 状态切换放在释放规划锁之后，避免前端刚看到 plan 就发对话/保存时撞上「上一轮还在进行」
        if not self._alive(st):
            return
        if err is None:
            meta["stage"] = "plan"
            meta["status"] = "planning"
            self._log(st, f"拆解完成：{len(result['features'])} 个功能、{len(result['notes'])} 条设计备注", "ok")
        else:
            meta["stage"] = "error"
            meta["status"] = "error"
            meta["error"] = f"规划失败：{err}"[:500]
            diag = getattr(err, "detail", None)
            meta["error_detail"] = diag if isinstance(diag, dict) else None
            self._log(st, meta["error"], "error")
        meta["updated_at"] = now_ts()
        self._persist(st)

    def _apply_plan(self, st: dict, result: dict, user_text: str = "", agent: bool = True) -> None:
        meta = st["meta"]
        plan = meta.setdefault("plan", {})
        chat = plan.setdefault("chat", [])
        if user_text:
            chat.append({"role": "user", "text": user_text, "t": now_ts()})
        if agent and result.get("reply"):
            chat.append({"role": "agent", "text": result["reply"], "t": now_ts()})
        plan["chat"] = chat[-60:]
        plan["notes"] = result.get("notes") or plan.get("notes") or []
        plan["features"] = result.get("features") or plan.get("features") or []
        plan["blueprint"] = result.get("blueprint") or plan.get("blueprint") or {}
        plan["requires"] = result.get("requires") if "requires" in result else (plan.get("requires") or [])
        bp = plan["blueprint"]
        if bp.get("mod_name"):
            meta["name"] = safe_name(bp["mod_name"], meta["name"])
        if bp.get("summary"):
            meta["summary"] = bp["summary"][:300]
        meta["updated_at"] = now_ts()
        self._persist(st)

    def chat(self, pid: str, text: str) -> dict:
        """规划对话：同步跑一轮，返回更新后的项目。"""
        st = self.states.get(pid)
        if not st:
            raise KeyError("项目不存在")
        text = (text or "").strip()
        if len(text) < 1:
            raise ValueError("说点什么再发")
        if len(text) > 2000:
            raise ValueError("一次最多 2000 字")
        meta = st["meta"]
        if meta.get("status") in ("building",):
            raise ValueError("正在构建，等这一版出完再改")
        cfg = get_settings()
        if not cfg.get("api_key"):
            raise AIError("尚未配置 API Key，请先到设置页填写")
        lk = self._plan_lock(pid)
        if not lk.acquire(blocking=False):
            raise ValueError("上一轮拆解还在进行，等它出结果再发")
        try:
            plan = meta.get("plan") or {}
            result = planmod.generate(cfg, meta, plan if plan.get("features") else None, text,
                                      plan.get("chat") or [], materials=self.materials(pid))
            self._apply_plan(st, result, user_text=text)
            meta["stage"] = "plan"
            meta["status"] = "planning"
            meta["error"] = ""
            self._persist(st)
        finally:
            lk.release()
        return self.public(pid)

    def save_plan(self, pid: str, plan: dict) -> dict:
        """保存用户在界面上手工调过的字段/备注/前置。"""
        st = self.states.get(pid)
        if not st:
            raise KeyError("项目不存在")
        meta = st["meta"]
        if not isinstance(plan, dict):
            raise ValueError("规划格式不对")
        lk = self._plan_lock(pid)
        if not lk.acquire(blocking=False):
            raise ValueError("上一轮拆解还在进行，等它出结果再保存")
        try:
            cur = meta.setdefault("plan", {"chat": []})
            merged = planmod.normalize_plan(
                {
                    "reply": (cur.get("chat") or [{}])[-1].get("text", "") if cur.get("chat") else "",
                    "notes": plan.get("notes", cur.get("notes")),
                    "features": plan.get("features", cur.get("features")),
                    "blueprint": plan.get("blueprint", cur.get("blueprint")),
                    "requires": plan.get("requires", cur.get("requires")),
                },
                cur,
                meta,
                strict=True,
            )
            cur["notes"] = merged["notes"]
            cur["features"] = merged["features"]
            cur["blueprint"] = merged["blueprint"]
            cur["requires"] = merged["requires"]
            meta["updated_at"] = now_ts()
            self._persist(st)
        finally:
            lk.release()
        return self.public(pid)

    def build(self, pid: str, extra: str = "", label: str = "", mode: str = "fast") -> dict:
        st = self.states.get(pid)
        if not st:
            raise KeyError("项目不存在")
        meta = st["meta"]
        if meta.get("status") == "building":
            raise ValueError("已经在构建中")
        plan = meta.get("plan") or {}
        if not (plan.get("features") or plan.get("notes")):
            raise ValueError("还没有规划，先说清楚要做什么")
        meta["status"] = "building"
        meta["stage"] = "building"
        meta["error"] = ""
        meta["error_detail"] = None
        meta["build_started_at"] = now_ts()
        self._persist(st)
        n = len(meta.get("versions") or []) + 1
        auto = label or ("初始生成" if n == 1 else f"第 {n - 1} 次修改")
        threading.Thread(target=self._generate, args=(pid, extra, auto, mode),
                         daemon=True, name=f"build-{pid}").start()
        return self.public(pid)

    def retarget(self, pid: str, mc_version: str | None = None,
                 framework: str | None = None) -> dict:
        """换 Minecraft 版本 / 加载器后重出一版。"""
        st = self.states.get(pid)
        if not st:
            raise KeyError("项目不存在")
        meta = st["meta"]
        if meta.get("status") == "building":
            raise ValueError("正在构建，等这一版出完再换")
        changed: list[str] = []
        loader_switched = False
        if mc_version and str(mc_version).strip() != meta.get("mc_version"):
            meta["mc_version"] = str(mc_version).strip()[:16]
            changed.append("Minecraft " + meta["mc_version"])
        if framework and meta.get("kind") == "java_mod" and framework != meta.get("framework"):
            if framework not in ("fabric", "forge", "neoforge"):
                raise ValueError("未知的加载器")
            meta["framework"] = framework
            changed.append(framework)
            loader_switched = True
        if not changed:
            raise ValueError("版本没有变化")
        if loader_switched:
            # 加载器换了，工程形态完全不同（纯数据 jar ↔ Gradle 源码工程）。
            # 旧文件残留会让打包判定混乱（比如 fabric.mod.json 混进 forge 工程），
            # 上一版已在 versions/ 归档，这里清空工作区重新生成
            util_rmtree_force(self._dir(pid) / "files")
            meta["output"] = None
            self._log(st, "加载器变了，旧工程已归档，清空工作区重新生成…")
        self._persist(st)
        return self.build(pid, extra="目标环境改成 " + "、".join(changed) + "，相关依赖与元数据要一起改",
                          label="适配 " + "、".join(changed))

    def modify(self, pid: str, text: str, mode: str = "fast") -> dict:
        """改一版：先把修改意见吃进规划，再重新构建成新版本。"""
        st = self.states.get(pid)
        if not st:
            raise KeyError("项目不存在")
        text = (text or "").strip()
        if len(text) < 2:
            raise ValueError("说说想改什么")
        meta = st["meta"]
        if meta.get("status") == "building":
            raise ValueError("正在构建，等这一版出完再改")
        meta["status"] = "building"
        meta["stage"] = "building"
        meta["error"] = ""
        meta["error_detail"] = None
        self._persist(st)
        threading.Thread(target=self._modify_worker, args=(pid, text, mode),
                         daemon=True, name=f"mod-{pid}").start()
        return self.public(pid)

    def _modify_worker(self, pid: str, text: str, mode: str) -> None:
        st = self.states.get(pid)
        if not st:
            return
        meta = st["meta"]
        try:
            cfg = get_settings()
            if not cfg.get("api_key"):
                raise AIError("尚未配置 API Key，请先到设置页填写")
            self._log(st, "先理解你的修改，更新功能卡片…")
            plan = meta.get("plan") or {}
            result = planmod.generate(cfg, meta, plan, text, plan.get("chat") or [],
                                      materials=self.materials(pid))
            if not self._alive(st):
                return
            self._apply_plan(st, result, user_text=text)
            self._log(st, "规划已更新，开始按新参数重写…", "ok")
        except Exception as exc:  # noqa: BLE001
            if not self._alive(st):
                return
            meta["status"] = "error"
            meta["stage"] = "error"
            meta["error"] = f"修改失败：{exc}"[:500]
            self._log(st, meta["error"], "error")
            meta["updated_at"] = now_ts()
            self._persist(st)
            return
        n = len(meta.get("versions") or []) + 1
        self._generate(pid, text, f"第 {n - 1} 次修改", mode)

    def _log(self, st: dict, msg: str, level: str = "info") -> None:
        with self.lock:
            if not self._alive(st):
                return
            st["meta"].setdefault("log", []).append({"t": now_ts(), "msg": msg, "level": level})
            st["meta"]["log"] = st["meta"]["log"][-120:]
            self._persist(st)

    def _generate(self, pid: str, extra: str = "", label: str = "", mode: str = "fast") -> None:
        st = self.states.get(pid)
        if not st:
            return
        meta = st["meta"]
        root = self._dir(pid) / "files"
        try:
            cfg = get_settings()
            if not cfg.get("api_key"):
                raise AIError("尚未配置 API Key，请先到设置页填写")
            client = AIClient(cfg)
            spec = _spec_for(meta)
            head = ""
            fw = (meta.get("framework") or "fabric").lower()
            if meta["kind"] == "java_mod":
                spec = spec + "\n" + JAVA_MOD_SPECS.get(fw, JAVA_MOD_SPECS["fabric"])
                head = f"\n模组加载器：{fw}。Minecraft 版本：{meta['mc_version']}。"
                if fw == "fabric":
                    head += "必须按纯数据 Fabric 模组实现（禁止 .java 与 build.gradle，fabric.mod.json 的 depends 含 fabric-api），产物会被直接打包成可安装的 .jar 丢进 mods 文件夹运行。"
                else:
                    head += "该加载器必须输出完整 Gradle 源码工程（需要玩家自行编译），README 写清构建步骤。"
            plan = meta.get("plan") or {}
            spec_text = planmod.plan_to_spec(plan, meta) if plan.get("features") else ""
            mat_lines = self._materials_lines(pid)[:20]
            mat_text = ""
            if mat_lines:
                mat_text = (
                    "\n项目素材（用户已上传到 materials/ 目录，AI 不能凭空重画）：\n"
                    + "\n".join(mat_lines)
                    + "\n使用方式：玩法需要用到这些素材时（比如把某张图当物品/方块贴图、音效、模型），"
                    "在 files 里加入一项：{\"path\": \"目标相对路径\", \"content\": \"@material:素材文件名\"}，"
                    "系统会自动把素材原文件按二进制原样复制到该路径；之后在 json/代码里按这个路径正常引用。"
                    "不要手写 base64，也不要把素材放进 assets_needed 让画师重画一遍。"
                )
            change = ""
            if extra:
                change = f"\n本次修改要求：{extra}\n"
                if mode == "pro":
                    change += "改动较大，可以重构受影响的文件，但必须保持整个工程能跑。\n"
                else:
                    change += "尽量只改与这次要求相关的文件，其余文件保持原样。\n"
            user = (
                f"需求：{meta['prompt']}\n"
                f"{change}"
                f"{spec_text}\n"
                f"目标：{KINDS[meta['kind']]['label']}\n"
                f"Minecraft 版本：{meta['mc_version']}\n"
                f"pack_format：{meta['pack_format']}{_pack_fmt_note(meta)}"
                f"{head}{mat_text}\n"
                f"结构要求：\n{spec}\n\n"
                "请严格按照上面的功能规格与参数默认值实现，直接给出完整工程文件。"
            )
            def run_gen(feedback: str) -> tuple[dict, int]:
                """调用 AI 生成一版工程并写入（feedback 非空表示上一版不合格，要求重画）。"""
                user_fb = user + (
                    f"\n上一版不合格原因：{feedback}\n请重新给出完整、合格的工程文件。"
                    if feedback else ""
                )
                content = client.chat(
                    [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": user_fb},
                    ],
                    json_mode=True,
                    max_tokens=min(int(cfg.get("max_tokens", 8192) or 8192), 16000),
                )
                d = extract_json(content)
                if not self._alive(st):
                    raise AIError("项目已删除")
                if not isinstance(d, dict):
                    raise AIError("模型返回结构不正确")
                fl = d.get("files") or []
                if not isinstance(fl, list) or not fl:
                    raise AIError("模型没有返回任何文件")
                n = 0
                tb = 0
                for item in fl[:60]:
                    if not self._alive(st):
                        raise AIError("项目已删除")
                    if not isinstance(item, dict):
                        continue
                    rel = str(item.get("path", "")).strip()
                    body = item.get("content", "")
                    mat_name = item.get("material")
                    if not rel or (not isinstance(body, str) and not isinstance(mat_name, str)):
                        continue
                    try:
                        target = resolve_child(root, rel)
                    except ValueError:
                        continue
                    # 素材引用：@material:文件名 或 {"path":..., "material":"文件名"}
                    ref = mat_name.strip() if isinstance(mat_name, str) else ""
                    if not ref and isinstance(body, str) and body.strip().startswith("@material:"):
                        ref = body.strip()[len("@material:"):].strip()
                    if ref:
                        src = self._material_file(pid, ref)
                        if src is None:
                            self._log(st, f"AI 引用了不存在的素材 {ref}，已跳过 {rel}", "warn")
                            continue
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(src, target)
                        n += 1
                        tb += min(src.stat().st_size, 4_000_000)
                        continue
                    if not isinstance(body, str):
                        continue
                    if len(body) > 400_000 or tb + len(body) > 4_000_000:
                        continue
                    body = _normalize_generated_text(rel, body)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(body, encoding="utf-8")
                    n += 1
                    tb += len(body)
                if not n:
                    raise AIError("生成的文件全部无效")
                return d, n

            self._log(st, f"调用 {cfg.get('model')} 生成工程…")
            data, written = run_gen("")
            assets = data.get("assets_needed") or []

            # 纯数据守卫（仅 Fabric）：带 .java / build.gradle 的工程打不出可运行的
            # .jar。清空工作区后带反馈重生成，最多 3 轮，反馈逐轮加压；仍失败
            # 则保留现场并明确报错（蓝图页会出现「转成纯数据」按钮兜底）。
            if meta["kind"] == "java_mod" and (meta.get("framework") or "fabric").lower() == "fabric":
                for round_no in range(1, 4):
                    java_hits = [str(p.relative_to(root)) for p in root.rglob("*.java")]
                    has_gradle = (
                        (root / "build.gradle").is_file()
                        or (root / "settings.gradle").is_file()
                        or (root / "gradle.properties").is_file()
                    )
                    if not java_hits and not has_gradle:
                        break
                    self._log(st, f"第 {round_no} 次检测到 Java 工程痕迹（打不出可运行的 .jar），要求 AI 改成纯数据实现…")
                    util_rmtree_force(root)
                    extra = (
                        "注意：连续多轮违反。下面这一轮输出前先自查 files 数组，"
                        "任何 path 只要含 .java、build.gradle、settings.gradle、gradle.properties 就一律不许出现。"
                        if round_no >= 2 else ""
                    )
                    try:
                        data, written = run_gen(
                            "工程里出现了 .java / build.gradle 等 Java 工程文件，"
                            "这无法编译，也打不出可运行的 .jar。必须改为 Fabric 纯数据模组："
                            "只用 fabric.mod.json（depends 含 fabric-api）+ data/**（mcfunction、进度、配方、战利品表、标签），"
                            "所有逻辑（概率掉落、效果、提示、计分）都用数据包能力实现，"
                            "严禁任何 .java 文件与 Gradle 文件。" + extra
                        )
                        assets = data.get("assets_needed") or []
                    except AIError:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        self._log(st, f"纯数据重生成失败：{str(exc)[:120]}", "error")
                        if not any(root.rglob("*")):
                            raise AIError("重生成失败且工作区已空，请重建项目")
                        break
                    if any(root.rglob("*.java")) or any(
                        (root / n).is_file() for n in ("build.gradle", "settings.gradle", "gradle.properties")
                    ):
                        if round_no == 3:
                            raise AIError(
                                "AI 连续 4 轮坚持生成 Java 工程，无法打包。"
                                "建议换更强的模型重建，或点蓝图页的「转成纯数据」再试一次"
                            )
                        continue
                    self._log(st, f"第 {round_no} 轮已改为纯数据实现，可打包为 .jar", "ok")
                    break

            # 缺文件先让 AI 自己补；补不齐直接报错，不写模板
            missing = self._missing_required(root, meta)
            if missing:
                self._log(st, f"缺 {len(missing)} 个必需文件，让 AI 补齐…")
                self._log(st, "缺失：" + "、".join(missing[:8]))
                try:
                    more = self._fill_missing(client, cfg, root, meta, missing)
                except Exception as exc:  # noqa: BLE001
                    self._log(st, f"AI 补齐失败：{str(exc)[:120]}", "error")
                    more = 0
                written += more
                missing = self._missing_required(root, meta)
                if missing:
                    raise AIError(
                        "AI 两轮都没补齐必需文件：" + "、".join(missing[:8])
                        + "。已停止生成，不会用模板骨架凑数；请调高 max_tokens 或换更强的模型后重建"
                    )
                self._log(st, f"AI 补齐完成，共 {more} 个文件", "ok")

            # 贴图全部交给 AI 逐像素画；画不出来就报错，不做程序占位
            if len(assets) > 80:
                raise AIError(f"模型一次要了 {len(assets)} 张贴图，超过单次上限 80；请缩小工程范围后重建")
            pending: list[tuple[Path, str, dict]] = []
            for a in assets[:80]:
                if not isinstance(a, dict):
                    continue
                rel = str(a.get("path", "")).strip()
                if not rel.lower().endswith((".png", ".jpg", ".jpeg")):
                    continue
                try:
                    target = resolve_child(root, rel)
                except ValueError:
                    continue
                if target.exists():
                    continue
                pending.append((target, rel, a))

            # 基岩包图标也由 AI 画，不用程序拼
            if meta["kind"].startswith("bedrock_"):
                icon = root / "pack_icon.png"
                if not icon.exists() and not any(t == icon for t, _r, _a in pending):
                    pending.append((
                        icon,
                        "pack_icon.png",
                        {
                            "path": "pack_icon.png",
                            "description": (
                                f"《我的世界》{KINDS[meta['kind']]['label']}图标，主题："
                                f"{meta.get('project_name') or meta['name']}，{meta['summary'] or meta['prompt'][:60]}"
                            ),
                            "width": 64,
                            "height": 64,
                        },
                    ))

            painted = 0
            failed: list[str] = []
            if pending:
                self._log(st, f"让 AI 逐像素画 {len(pending)} 张贴图（小图两轮、大图三轮）…")

            if pending:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    jobs = {
                        pool.submit(
                            paint_texture, cfg, rel,
                            str(a.get("description", "")), a.get("width", 16), a.get("height", 16),
                        ): (target, a)
                        for target, rel, a in pending
                    }
                    for fut in as_completed(jobs):
                        target, a = jobs[fut]
                        try:
                            img = fut.result()
                        except Exception as exc:  # noqa: BLE001
                            self._log(st, f"贴图 {a.get('path')} 绘制失败：{str(exc)[:80]}", "error")
                            img = None
                        if img is None:
                            failed.append(str(a.get("path") or target.name))
                            continue
                        target.parent.mkdir(parents=True, exist_ok=True)
                        img.save(target, format="PNG")
                        painted += 1

            if failed:
                raise AIError(
                    f"{len(failed)} 张贴图多轮都没画出来：{'、'.join(failed[:6])}"
                    + ("…" if len(failed) > 6 else "")
                    + "。已停止生成，不会用程序占位图冒充 AI 作品；请重试或换更强的模型"
                )

            meta["summary"] = str(data.get("summary", ""))[:500]
            meta["project_name"] = str(data.get("project_name", ""))[:80]
            if meta["project_name"]:
                meta["name"] = safe_name(meta["project_name"], meta["name"])
            if painted:
                self._log(st, f"生成完成：{written} 个文本文件，{painted} 张 AI 贴图（全部由 AI 逐像素画）", "ok")
            else:
                self._log(st, f"生成完成：{written} 个文本文件，贴图沿用已有资源", "ok")
            self._log(st, "可以直接改代码、替换贴图，然后打包下载。", "ok")
            # 先把版本快照落好，再翻 ready：避免前端读到「已就绪但版本还没写」的中间态
            if not self._alive(st):
                return
            try:
                self._snapshot(pid, label, extra or meta["prompt"])
            except OSError as snap_exc:
                # 部分 ROM 对克隆/恢复过的目录有存储限制；生成产物不受影响，
                # 只是这一版进不了版本历史，下次构建会重试
                self._log(st, f"版本快照写入失败（{snap_exc}），本次产物仍可打包下载；"
                              f"建议完全退出应用后重新打开再试", "error")
            meta["status"] = "ready"
            meta["stage"] = "ready"
            meta["error"] = ""
            meta["error_detail"] = None
            self._persist(st)
        except Exception as exc:
            if not self._alive(st):
                return
            meta["status"] = "error"
            meta["stage"] = "error"
            meta["error"] = str(exc)[:500]
            diag = getattr(exc, "detail", None)
            meta["error_detail"] = diag if isinstance(diag, dict) else None
            self._log(st, f"生成失败：{exc}", "error")
            if diag:
                self._log(st, "请求诊断：" + str(diag)[:400], "error")
            self._log(st, traceback.format_exc()[-600:], "error")
        finally:
            if self._alive(st):
                meta["updated_at"] = now_ts()
                self._persist(st)

    # ------------------------------------------------------------ 纯数据模组
    def _find_fabric_meta(self, root: Path) -> Path | None:
        for rel in ("fabric.mod.json", "src/main/resources/fabric.mod.json"):
            p = root / rel
            if p.is_file():
                return p
        return None

    def _data_mod_route(self, root: Path, meta: dict) -> bool:
        """这版模组走的是「纯数据 Fabric 模组」路线吗？

        判据：加载器是 Fabric、没有 build.gradle、没有任何 .java、
        有 fabric.mod.json 或 data/ 目录（即 AI 按纯数据规格输出了）。
        """
        if str(meta.get("framework") or "").lower() != "fabric":
            return False
        if (root / "build.gradle").is_file() or any(root.rglob("*.java")):
            return False
        return self._find_fabric_meta(root) is not None or (root / "data").is_dir()

    def _data_mod_ready(self, root: Path) -> bool:
        """纯数据模组是否完整到能打 .jar。"""
        if self._find_fabric_meta(root) is None:
            return False
        if any(root.rglob("*.java")):
            return False
        return self._data_content_ok(root)

    def _data_content_ok(self, root: Path) -> bool:
        """data/ 在工程根或 src/main/resources/ 下都算（后者打包时会归位到 jar 根）。"""
        for rel in ("data", "src/main/resources/data"):
            d = root / rel
            if d.is_dir() and any(d.rglob("*")):
                return True
        return False

    def _pack_data_jar(self, root: Path, out: Path) -> None:
        """把纯数据 Fabric 模组打成 .jar：fabric.mod.json 与 data/ 必须位于 jar 根。"""
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            seen: set[str] = set()
            for path in sorted(root.rglob("*")):
                if not path.is_file():
                    continue
                rel = path.relative_to(root).as_posix()
                # 没有 Gradle 编译时，src/main/resources 就是 jar 的根（等价于 processResources）
                if rel.startswith("src/main/resources/"):
                    rel = rel[len("src/main/resources/"):]
                if not rel or rel in seen:
                    continue
                seen.add(rel)
                zi = zipfile.ZipInfo(rel, date_time=time.localtime(path.stat().st_mtime)[:6])
                zi.compress_type = zipfile.ZIP_DEFLATED
                zout.writestr(zi, path.read_bytes())

    # ------------------------------------------------------------ 版本
    def _snapshot(self, pid: str, label: str, prompt: str) -> None:
        st = self.states[pid]
        meta = st["meta"]
        root = self._dir(pid) / "files"
        versions = meta.setdefault("versions", [])
        n = len(versions) + 1
        dest = self._dir(pid) / "versions" / f"v{n}" / "files"
        util_rmtree_force(dest.parent)
        dest.parent.mkdir(parents=True, exist_ok=True)
        count = util_copy_tree_plain(root, dest)
        versions.append({
            "v": n,
            "label": label or ("初始生成" if n == 1 else f"第 {n - 1} 次修改"),
            "prompt": (prompt or "")[:500],
            "status": "ready",
            "created_at": now_ts(),
            "files": count,
        })
        meta["current_version"] = n
        meta["output"] = None
        self._persist(st)

    def switch_version(self, pid: str, v: int) -> dict:
        st = self.states.get(pid)
        if not st:
            raise KeyError("项目不存在")
        meta = st["meta"]
        if meta.get("status") == "building":
            raise ValueError("构建中不能切版本")
        src = self._dir(pid) / "versions" / f"v{v}" / "files"
        if not src.is_dir():
            raise ValueError("这个版本的文件不在了")
        root = self._dir(pid) / "files"
        util_rmtree_force(root)
        try:
            util_copy_tree_plain(src, root)
        except OSError as exc:
            raise ValueError(
                f"切版本时写入工作区被系统拒绝（{exc}）。"
                "请完全退出应用后重新打开再试；仍失败可重启手机"
            ) from exc
        meta["current_version"] = v
        meta["output"] = None
        meta["updated_at"] = now_ts()
        self._persist(st)
        self._log(st, f"已切到 v{v}", "ok")
        return self.public(pid)

    def source_path(self, pid: str) -> Path:
        st = self.states.get(pid)
        if not st:
            raise KeyError("项目不存在")
        meta = st["meta"]
        root = self._dir(pid) / "files"
        if not any(root.rglob("*")):
            raise ValueError("项目还没有文件")
        out = self._dir(pid) / "out" / f"{safe_name(meta['name'])}-source.zip"
        out.parent.mkdir(parents=True, exist_ok=True)
        build_zip_from_dir(root, out)
        return out

    def validate(self, pid: str) -> dict:
        """静态自检：能查的查一遍，查不了的直说查不了。"""
        st = self.states.get(pid)
        if not st:
            raise KeyError("项目不存在")
        meta = st["meta"]
        root = self._dir(pid) / "files"
        issues: list[dict] = []

        def add(level: str, text: str) -> None:
            issues.append({"level": level, "text": text})

        json_files = list(root.rglob("*.json"))
        bad_json = 0
        for p in json_files:
            try:
                data = json.loads(read_text(p))
            except Exception as exc:  # noqa: BLE001
                bad_json += 1
                add("error", f"{p.relative_to(root).as_posix()} JSON 语法错误：{str(exc)[:80]}")
                if bad_json >= 8:
                    break
                continue
            rel_p = p.relative_to(root).as_posix()
            if p.name == "pack.mcmeta":
                pack = data.get("pack") if isinstance(data, dict) else None
                if not isinstance(pack, dict):
                    add("error", f"{rel_p} 里缺少 pack 对象")
                else:
                    for k in ("pack_format", "min_format", "max_format"):
                        if k in pack and not isinstance(pack[k], (int, float)):
                            add("error", f"{rel_p} 的 {k} 必须是数字（现在不是），游戏会拒绝加载")
            elif p.name == "manifest.json" and isinstance(data, dict):
                mods = data.get("modules")
                if not isinstance(mods, list) or not mods:
                    add("error", f"{rel_p} 缺少 modules 数组")
                if not isinstance(data.get("header"), dict):
                    add("error", f"{rel_p} 缺少 header 对象")

        missing = self._missing_required(root, meta)
        for m in missing[:8]:
            add("error", f"缺少必需文件：{m}")

        # 1.21 起数据包目录名改为单数，旧复数目录放进去游戏不会识别
        if meta["kind"] in ("java_datapack", "java_mod") and _ver_tuple(meta.get("mc_version")) >= (1, 21, 0):
            legacy_names = {"functions", "advancements", "recipes", "loot_tables", "predicates", "item_modifiers"}
            bad_dirs = sorted(
                p.relative_to(root).as_posix() for p in root.rglob("*")
                if p.is_dir() and p.name in legacy_names
            )
            if bad_dirs:
                add("error", "1.21 起数据包目录要用单数（function/advancement/recipe/loot_table 等），请改名：" + "、".join(bad_dirs[:4]))
        if meta["kind"] in ("java_resourcepack", "java_datapack") and _ver_tuple(meta.get("mc_version")) >= (1, 21, 9):
            pack = root / "pack.mcmeta"
            if pack.is_file():
                try:
                    pdata = json.loads(read_text(pack)).get("pack") or {}
                except Exception:  # noqa: BLE001
                    pdata = {}
                if "min_format" not in pdata or "max_format" not in pdata:
                    add("error", "pack.mcmeta 需要 min_format 与 max_format（1.21.9 起不再用 pack_format）")

        lang_files = list(root.rglob("*lang/*.json")) + list(root.rglob("*.lang"))
        empty_lang = [p for p in lang_files if p.stat().st_size < 8]
        for p in empty_lang[:4]:
            add("warn", f"{p.relative_to(root).as_posix()} 几乎是空的")

        textures = list(root.rglob("*.png"))
        tiny = [p for p in textures if p.stat().st_size < 80]
        for p in tiny[:4]:
            add("warn", f"{p.relative_to(root).as_posix()} 只有 {p.stat().st_size} 字节，可能是坏图")

        # 引用但缺失的贴图
        refs: set[str] = set()
        for p in json_files[:200]:
            try:
                body = read_text(p)
            except Exception:
                continue
            for m in re.finditer(r"([a-z0-9_./-]+\.png)", body):
                refs.add(m.group(1))
        for ref in list(refs)[:60]:
            if "/" not in ref:
                continue
            cand = [q for q in textures if q.as_posix().endswith(ref)]
            if not cand:
                add("warn", f"JSON 里引用了贴图 {ref}，但工程里找不到")

        code = list(root.rglob("*.java")) + list(root.rglob("*.mcfunction"))
        if code:
            for p in code[:60]:
                body = read_text(p)
                if "TODO" in body or "此处省略" in body:
                    add("warn", f"{p.relative_to(root).as_posix()} 里还有 TODO/省略")
                    break

        if not issues:
            add("ok", f"{len(json_files)} 个 JSON 全部可解析，必需文件齐全")

        return {
            "ok": not any(i["level"] == "error" for i in issues),
            "issues": issues[:40],
            "stats": {
                "files": sum(1 for p in root.rglob("*") if p.is_file()),
                "json": len(json_files),
                "textures": len(textures),
                "java": len(list(root.rglob('*.java'))),
                "lang": len(lang_files),
            },
            "note": "这里做的是静态检查（语法、文件完整性、贴图引用），不跑 Gradle 编译，也不启动服务器。",
        }

    def _missing_required(self, root: Path, meta: dict) -> list[str]:
        """按类型检查必需文件，返回缺失项（给人看的名字）。"""
        kind = meta["kind"]
        missing: list[str] = []

        def need(rel: str) -> None:
            if not (root / rel).is_file():
                missing.append(rel)

        def need_any(pattern: str, label: str) -> None:
            if not any(root.glob(pattern)):
                missing.append(label)

        if kind == "java_resourcepack":
            need("pack.mcmeta")
            need("assets/minecraft/lang/zh_cn.json")
            need("assets/minecraft/lang/en_us.json")
        elif kind == "java_datapack":
            need("pack.mcmeta")
            need_any("data/**/*.mcfunction", "data/<namespace>/functions/main.mcfunction")
        elif kind == "java_mod":
            fw = str(meta.get("framework") or "fabric").lower()
            if self._data_mod_route(root, meta):
                # 纯数据 Fabric 模组：只要 fabric.mod.json + data/ 里有东西就算齐
                if self._find_fabric_meta(root) is None:
                    missing.append("fabric.mod.json")
                if not self._data_content_ok(root):
                    missing.append("data/<namespace>/function/main.mcfunction")
            else:
                need("build.gradle")
                need("settings.gradle")
                need("gradle.properties")
                if fw == "forge":
                    need("src/main/resources/META-INF/mods.toml")
                elif fw == "neoforge":
                    need("src/main/resources/META-INF/neoforge.mods.toml")
                else:
                    need("src/main/resources/fabric.mod.json")
                need_any("src/main/java/**/*.java", "src/main/java/<package>/ExampleMod.java")
                need_any("src/main/resources/assets/*/lang/zh_cn.json",
                         "src/main/resources/assets/<modid>/lang/zh_cn.json")
                need_any("src/main/resources/assets/*/lang/en_us.json",
                         "src/main/resources/assets/<modid>/lang/en_us.json")
        elif kind == "bedrock_resourcepack":
            need("manifest.json")
            need_any("texts/zh_CN.lang", "texts/zh_CN.lang")
            need_any("texts/en_US.lang", "texts/en_US.lang")
        elif kind == "bedrock_behaviorpack":
            need("manifest.json")
            need_any("texts/zh_CN.lang", "texts/zh_CN.lang")
            need_any("texts/en_US.lang", "texts/en_US.lang")
        elif kind == "bedrock_addon":
            need("RP/manifest.json")
            need("BP/manifest.json")
            need_any("RP/texts/zh_CN.lang", "RP/texts/zh_CN.lang")
            need_any("BP/texts/zh_CN.lang", "BP/texts/zh_CN.lang")
        return missing

    def _fill_missing(self, client: AIClient, cfg: dict, root: Path, meta: dict,
                      missing: list[str]) -> int:
        """让 AI 只补缺失文件，不重写已有内容。"""
        existing = sorted(
            p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()
        )[:60]
        user = (
            f"需求：{meta['prompt']}\n"
            f"目标：{KINDS[meta['kind']]['label']}（Minecraft {meta['mc_version']}，"
            f"pack_format {meta['pack_format']}{_pack_fmt_note(meta)}）\n"
            f"结构要求：\n{_spec_for(meta)}\n\n"
            f"已有文件（不要重复输出）：{json.dumps(existing, ensure_ascii=False)}\n"
            f"缺失的必需文件：{json.dumps(missing, ensure_ascii=False)}\n\n"
            "请只输出这些缺失文件的完整内容，路径必须和缺失列表一致；"
            "assets_needed 可以为空。仍然只输出 JSON。"
        )
        content = client.chat(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user},
            ],
            json_mode=True,
            max_tokens=min(int(cfg.get("max_tokens", 8192) or 8192), 12000),
        )
        data = extract_json(content)
        files = data.get("files") if isinstance(data, dict) else None
        wrote = 0
        for item in (files or [])[:40]:
            if not isinstance(item, dict):
                continue
            rel = str(item.get("path", "")).strip()
            body = item.get("content", "")
            mat_name = item.get("material")
            if not rel or (not isinstance(body, str) and not isinstance(mat_name, str)):
                continue
            try:
                target = resolve_child(root, rel)
            except ValueError:
                continue
            if target.exists():
                continue
            ref = mat_name.strip() if isinstance(mat_name, str) else ""
            if not ref and isinstance(body, str) and body.strip().startswith("@material:"):
                ref = body.strip()[len("@material:"):].strip()
            if ref:
                src = self._material_file(meta["id"], ref)
                if src is not None:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, target)
                    wrote += 1
                continue
            if not isinstance(body, str):
                continue
            body = _normalize_generated_text(rel, body)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body, encoding="utf-8")
            wrote += 1
        return wrote

    # ------------------------------------------------------------ files
    def _files_root(self, pid: str) -> Path:
        if pid not in self.states:
            raise KeyError("项目不存在")
        return self._dir(pid) / "files"

    def files(self, pid: str) -> list[dict]:
        root = self._files_root(pid)
        out = []
        for p in sorted(root.rglob("*")):
            if p.is_dir() or p.name == "project.json":
                continue
            rel = p.relative_to(root).as_posix()
            ext = p.suffix.lower()
            out.append({
                "path": rel,
                "size": p.stat().st_size,
                "ext": ext,
                "text": ext in {".json", ".mcmeta", ".lang", ".txt", ".md", ".java", ".gradle",
                                 ".properties", ".toml", ".yml", ".yaml", ".mcfunction", ".js",
                                 ".ts", ".xml", ".html", ".css", ".snbt", ".csv", ""},
                "image": ext in {".png", ".jpg", ".jpeg", ".gif", ".webp"},
            })
        return out

    def read_file(self, pid: str, rel: str) -> str:
        root = self._files_root(pid)
        p = resolve_child(root, rel)
        if not p.is_file():
            raise KeyError("文件不存在")
        if p.stat().st_size > 2_000_000:
            raise ValueError("文件过大，无法在编辑器打开")
        return read_text(p)

    def write_file(self, pid: str, rel: str, content: str) -> dict:
        if len(content.encode("utf-8")) > 2_000_000:
            raise ValueError("文件过大")
        root = self._files_root(pid)
        p = resolve_child(root, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        self._sync_version(pid, rel, p)
        return {"path": rel, "size": p.stat().st_size}

    def delete_file(self, pid: str, rel: str) -> None:
        root = self._files_root(pid)
        p = resolve_child(root, rel)
        if p.is_file():
            p.unlink()
        v = (self.states.get(pid) or {}).get("meta", {}).get("current_version")
        if v:
            snap = resolve_child(self._dir(pid) / "versions" / f"v{v}" / "files", rel)
            if snap.is_file():
                snap.unlink()

    def _sync_version(self, pid: str, rel: str, src: Path) -> None:
        """工作区改了文件，同步到当前版本快照，避免切版本后改动丢失。"""
        st = self.states.get(pid)
        if not st or not src.is_file():
            return
        v = st["meta"].get("current_version")
        if not v:
            return
        try:
            dst = resolve_child(self._dir(pid) / "versions" / f"v{v}" / "files", rel)
        except ValueError:
            return
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
        except OSError:
            # 版本快照同步失败不打断工作区保存；切版本时会有完整快照兜底
            pass

    def save_asset(self, pid: str, rel: str, upload: Path) -> dict:
        if upload.stat().st_size > 30_000_000:
            raise ValueError("素材不能超过 30MB")
        root = self._files_root(pid)
        p = resolve_child(root, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(upload, p)
        self._sync_version(pid, rel, p)
        return {"path": rel, "size": p.stat().st_size}

    # ------------------------------------------------------------ 项目素材
    def _materials_dir(self, pid: str) -> Path:
        if pid not in self.states:
            raise KeyError("项目不存在")
        d = self._dir(pid) / "materials"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def materials(self, pid: str) -> list[dict]:
        d = self._materials_dir(pid)
        out = []
        for p in sorted(d.iterdir()):
            if not p.is_file():
                continue
            ext = p.suffix.lower().lstrip(".")
            out.append({
                "name": p.name,
                "size": p.stat().st_size,
                "kind": "image" if ext in {"png", "jpg", "jpeg", "webp"} else
                        ("audio" if ext in {"ogg", "mp3", "wav"} else
                         ("model" if ext in {"bbmodel", "json"} else "file")),
            })
        return out

    def _material_file(self, pid: str, name: str) -> Path | None:
        """按文件名找项目素材；路径必须落在 materials/ 内。"""
        try:
            p = resolve_child(self._materials_dir(pid), name)
        except (KeyError, ValueError):
            return None
        return p if p.is_file() else None

    def _materials_lines(self, pid: str) -> list[str]:
        lines = []
        for m in self.materials(pid):
            extra = ""
            if m.get("kind") == "image":
                try:
                    p = self._material_file(pid, m["name"])
                    if p:
                        with Image.open(p) as im:
                            extra = f"，{im.width}×{im.height} 像素"
                except Exception:
                    pass
            kb = max(1, int((m.get("size") or 0) / 1024))
            lines.append(f"- {m['name']}（{m.get('kind')}{extra}，约 {kb} KB）")
        return lines

    def add_material(self, pid: str, filename: str, upload: Path) -> dict:
        d = self._materials_dir(pid)
        if len([p for p in d.iterdir() if p.is_file()]) >= 20:
            raise ValueError("一个项目最多 20 个素材")
        if upload.stat().st_size > 20_000_000:
            raise ValueError("单个素材不能超过 20MB")
        ext = Path(filename).suffix.lower()
        if ext not in {".png", ".jpg", ".jpeg", ".webp", ".ogg", ".mp3", ".wav",
                       ".json", ".bbmodel", ".txt"}:
            raise ValueError("只支持 png/jpg/webp 贴图、ogg/mp3/wav 音频、json/bbmodel 模型")
        stem = safe_name(Path(filename).stem, "asset")
        name = f"{stem}{ext}"
        i = 1
        while (d / name).exists():
            name = f"{stem}_{i}{ext}"
            i += 1
        shutil.copyfile(upload, d / name)
        return {"name": name, "size": (d / name).stat().st_size}

    def delete_material(self, pid: str, name: str) -> None:
        d = self._materials_dir(pid)
        p = resolve_child(d, name)
        if p.is_file():
            p.unlink()

    def raw_path(self, pid: str, rel: str) -> tuple[Path, str]:
        root = self._files_root(pid)
        p = resolve_child(root, rel)
        if not p.is_file():
            raise KeyError("文件不存在")
        mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        return p, mime

    def pack(self, pid: str) -> dict:
        st = self.states.get(pid)
        if not st:
            raise KeyError("项目不存在")
        meta = st["meta"]
        root = self._dir(pid) / "files"
        if not any(root.rglob("*")):
            raise ValueError("项目还没有文件")
        missing = self._missing_required(root, meta)
        if missing:
            raise ValueError("缺少必需文件：" + "、".join(missing[:8]) + "，请重新生成后再打包")
        ext = KINDS[meta["kind"]]["ext"]
        note = ""
        if meta["kind"] == "java_mod" and self._data_mod_ready(root):
            ext = ".jar"
            note = "纯数据 Fabric 模组，需先安装 Fabric API 再放进 mods 文件夹使用"
        elif meta["kind"] == "java_mod":
            fw = (meta.get("framework") or "fabric").lower()
            if fw == "fabric":
                # Fabric 项目里混着 Java 工程文件：打 zip 只会让用户拿到没法用的
                # 源码包。直接拦下来，给明确的转化指引
                raise ValueError(
                    "这个工程还是 Java 源码，手机上打不出能运行的 .jar。"
                    "点蓝图页的「转成纯数据」按钮（或对 Steve 发「改成纯数据实现」）"
                    "重新生成后，下载就是可直接安装的 .jar"
                )
            note = "工程包含 Java 源码，已打包源码工程；需在电脑上运行 gradlew build 才能得到可用的 Mod"
        out = self._dir(pid) / "out" / f"{safe_name(meta['name'])}{ext}"
        out.parent.mkdir(parents=True, exist_ok=True)
        if ext == ".jar":
            self._pack_data_jar(root, out)
        else:
            build_zip_from_dir(root, out)
        meta["output"] = str(out)
        meta["updated_at"] = now_ts()
        self._persist(st)
        self._log(st, f"打包完成：{out.name}" + (f"（{note}）" if note else ""), "ok")
        return self.public(pid)

    def output_path(self, pid: str) -> Path:
        st = self.states.get(pid)
        if not st:
            raise KeyError("项目不存在")
        out = st["meta"].get("output")
        if not out or not Path(out).exists():
            self.pack(pid)
            out = st["meta"].get("output")
        return Path(out)

    def delete(self, pid: str) -> None:
        with self.lock:
            st = self.states.pop(pid, None)
            self._plan_locks.pop(pid, None)
        if st:
            st["cancel"].set()
        util_rmtree_force(self._dir(pid))
