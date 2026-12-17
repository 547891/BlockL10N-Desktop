"""通用工具：路径安全、JSON 存储、占位符保护、压缩包处理。"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
import zipfile
from pathlib import Path

import sys

if getattr(sys, "frozen", False):
    # PyInstaller 打包的 exe：只读资源在临时解包目录，数据放在 exe 旁边
    APP_DIR = Path(sys.executable).resolve().parent
    RES_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
else:
    APP_DIR = Path(__file__).resolve().parent.parent
    RES_DIR = APP_DIR
DATA_DIR = Path(os.environ.get("BLOCKL10N_DATA", APP_DIR / "data"))
JOBS_DIR = DATA_DIR / "jobs"
PROJECTS_DIR = DATA_DIR / "projects"
SETTINGS_FILE = DATA_DIR / "settings.json"
GLOSSARY_FILE = DATA_DIR / "glossary.json"

for _d in (DATA_DIR, JOBS_DIR, PROJECTS_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def new_id(prefix: str = "") -> str:
    return prefix + uuid.uuid4().hex[:12]


def now_ts() -> float:
    return time.time()


def fmt_time(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def read_json(path: Path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # tmp 名带进程+线程号：两个线程同时 persist 同一文件时不会互相覆盖 tmp，
    # 否则一个线程 replace 掉共享 tmp 后，另一个线程会 FileNotFoundError
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def safe_name(name: str, fallback: str = "file") -> str:
    name = os.path.basename(name or "")
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    return name or fallback


def safe_rel(path: str) -> str:
    """把压缩包内路径规整为安全的相对路径，阻止 zip slip。"""
    p = path.replace("\\", "/").lstrip("/")
    parts = [x for x in p.split("/") if x not in ("", ".", "..")]
    return "/".join(parts)


def resolve_child(root: Path, rel: str) -> Path:
    root = root.resolve()
    target = (root / safe_rel(rel)).resolve()
    if not str(target).startswith(str(root) + os.sep) and target != root:
        raise ValueError("非法路径")
    return target


def rmtree_force(p: Path) -> None:
    """尽力删目录：遇到只读文件/目录先加回写权限再删。

    部分 ROM 的存储隔离或残留只读位会让 shutil.rmtree(ignore_errors=True)
    静默删不掉，后续覆盖写就会 Permission denied。
    """
    if not p.exists():
        return

    def _onerr(func, path, _exc):
        try:
            os.chmod(path, 0o700)
            func(path)
        except OSError:
            pass

    shutil.rmtree(p, onerror=_onerr)


def copy_tree_plain(src: Path, dst: Path) -> int:
    """逐文件字节复制，不保留权限位/时间戳，返回文件数。

    shutil.copytree 的 copystat 会在某些 ROM（SELinux context 异常、
    克隆恢复过的目录）上抛 Permission denied，且聚合错误难以阅读。
    这里只拷内容，目标目录用默认权限新建。
    """
    count = 0
    for p in sorted(src.rglob("*")):
        rel = p.relative_to(src)
        target = dst / rel
        if p.is_symlink():
            continue
        if p.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "rb") as f:
            data = f.read()
        with open(target, "wb") as f:
            f.write(data)
        count += 1
    return count


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


# ---------------------------------------------------------------- 占位符保护
# 这些内容一旦被模型改写，游戏内就会丢参数 / 染色 / 换行，因此发送前替换为
# 稳定标记，收到译文后再还原。
PH_PATTERN = re.compile(
    r"§[0-9a-fk-orA-FK-OR]"          # Minecraft 颜色与格式码
    r"|\$\([^()\n]{1,24}\)"          # Patchouli $(l) $(br) 等格式标记
    r"|%(\d+\$)?[sd]"                 # printf 参数 %s / %1$s / %d
    r"|\$\{[^{}]{0,40}\}"             # ${var}
    r"|\{[^{}]{0,40}\}"               # {0} / {player}
    r"|<[^<>\n]{1,48}>"               # <color=...> / <br>
    r"|\\[nrt]"                       # 字面量 \n \r \t
)
PH_TOKEN_RE = re.compile(r"\[\[#(\d+)#\]\]")


def mask_placeholders(text: str) -> tuple[str, list[str]]:
    tokens: list[str] = []

    def repl(m: re.Match) -> str:
        tokens.append(m.group(0))
        return f"[[#{len(tokens) - 1}#]]"

    return PH_PATTERN.sub(repl, text), tokens


def unmask_placeholders(text: str, tokens: list[str]) -> tuple[str, list[int]]:
    missing: list[int] = []

    def repl(m: re.Match) -> str:
        idx = int(m.group(1))
        if 0 <= idx < len(tokens):
            return tokens[idx]
        missing.append(idx)
        return m.group(0)

    return PH_TOKEN_RE.sub(repl, text), missing


def placeholder_signature(text: str) -> list[str]:
    return sorted(PH_PATTERN.findall(text))


# ---------------------------------------------------------------- zip
def is_zip(path: Path) -> bool:
    try:
        return zipfile.is_zipfile(path)
    except Exception:
        return False


def extract_zip(src: Path, dest: Path) -> list[str]:
    dest.mkdir(parents=True, exist_ok=True)
    names: list[str] = []
    with zipfile.ZipFile(src) as zf:
        for info in zf.infolist():
            rel = safe_rel(info.filename)
            if not rel or info.is_dir():
                continue
            out = resolve_child(dest, rel)
            out.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as fsrc, open(out, "wb") as fdst:
                # 世界模板里可能有几百 MB 的 db 文件，不能整体读进内存
                shutil.copyfileobj(fsrc, fdst, 1024 * 1024)
            names.append(rel)
    return names


def rebuild_zip(src: Path, dest: Path, replacements: dict[str, Path], drop_prefixes=("META-INF/",)) -> None:
    """以原压缩包为底稿重建，替换指定条目，保留其余条目与目录结构。

    drop_prefixes 仅丢弃签名文件（.SF/.RSA/.DSA），避免改包后签名校验失败。
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    handled: set[str] = set()
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            name = safe_rel(info.filename)
            if info.is_dir():
                continue
            if info.filename.upper().startswith("META-INF/") and info.filename.upper().endswith(
                (".SF", ".RSA", ".DSA", ".EC")
            ):
                continue
            if name in replacements:
                data = replacements[name].read_bytes()
                handled.add(name)
            else:
                data = zin.read(info)
            zi = zipfile.ZipInfo(name, date_time=info.date_time)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = info.external_attr
            zout.writestr(zi, data)
        for name, path in replacements.items():
            if name in handled:
                continue
            zi = zipfile.ZipInfo(name, date_time=time.localtime()[:6])
            zi.compress_type = zipfile.ZIP_DEFLATED
            zout.writestr(zi, path.read_bytes())


SIGNATURE_RE = re.compile(r"^META-INF/[^/]+\.(SF|RSA|DSA|EC)$", re.I)


def build_zip_from_dir(src_dir: Path, dest: Path, root_in_zip: str = "",
                       drop_signatures: bool = False) -> None:
    """把目录打成 zip。

    drop_signatures=True 时丢掉 JAR 签名文件（META-INF/*.SF|.RSA|.DSA|.EC）：
    改过包内语言文件后旧签名必然对不上，留着会让游戏/加载器直接报签名校验失败。
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zout:
        for path in sorted(src_dir.rglob("*")):
            if path.is_dir():
                continue
            rel = path.relative_to(src_dir).as_posix()
            if drop_signatures and SIGNATURE_RE.match(rel):
                continue
            arc = f"{root_in_zip.rstrip('/')}/{rel}" if root_in_zip else rel
            zi = zipfile.ZipInfo(arc, date_time=time.localtime(path.stat().st_mtime)[:6])
            zi.compress_type = zipfile.ZIP_DEFLATED
            zout.writestr(zi, path.read_bytes())


def read_text(path: Path, limit: int = 8_000_000) -> str:
    data = path.read_bytes()[:limit]
    for enc in ("utf-8-sig", "utf-8", "utf-16", "latin-1"):
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", errors="replace")
