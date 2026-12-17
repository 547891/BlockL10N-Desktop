"""数据备份：把设置、术语表、译文、工程、皮肤打成一个 zip，可导出 / 导入。

升级安装（覆盖安装）不会清空应用私有目录，但卸载、换机、签名不一致时的重装都会。
所以这里提供两条兜底：

1. 版本号变化时，启动阶段自动把数据打包到 data/backups/ 下，保留最近若干份；
2. 设置页可以随时导出 / 导入一份完整备份，文件很小（只含文本与皮肤 PNG，
   不含解包出来的大文件，但包含已打包好的输出包）。

备份里刻意不带 jobs/*/work（解包后的源文件，动辄几百 MB），
只带 job.json / entries.json / out 下的成品，恢复后译文和成品都在，
重新打包需要重新上传原包。
"""
from __future__ import annotations

import os
import shutil
import tempfile
import time
import zipfile
from pathlib import Path

from .util import DATA_DIR, JOBS_DIR, PROJECTS_DIR, rmtree_force, safe_rel

MANIFEST = "blockl10n-backup.json"
BACKUP_DIR = DATA_DIR / "backups"
VERSION_STAMP = DATA_DIR / ".app_version"

# 单文件超过这个大小就不塞进备份（多为用户上传的大贴图 / 音频）
MAX_FILE = 32 * 1024 * 1024
# 解开备份时允许的最大总大小，防 zip bomb
MAX_RESTORE = 2 * 1024 * 1024 * 1024
MAX_ENTRIES = 60000


def _skip(path: Path) -> bool:
    try:
        return path.stat().st_size > MAX_FILE
    except OSError:
        return True


def build(dest: Path | None = None) -> Path:
    """打包一份备份，返回 zip 路径。"""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    if dest is None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dest = BACKUP_DIR / f"blockl10n-{stamp}.zip"

    counts = {"jobs": 0, "projects": 0, "skins": 0, "files": 0, "skipped": 0}
    tmp = dest.with_suffix(".part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for name in ("settings.json", "glossary.json"):
            src = DATA_DIR / name
            if src.is_file():
                zf.write(src, name)
                counts["files"] += 1

        # 皮肤：整目录都很小
        skins_dir = DATA_DIR / "skins"
        if skins_dir.is_dir():
            for p in skins_dir.rglob("*"):
                if not p.is_file():
                    continue
                if _skip(p):
                    counts["skipped"] += 1
                    continue
                rel = p.relative_to(DATA_DIR).as_posix()
                zf.write(p, rel)
                counts["files"] += 1
            counts["skins"] = sum(1 for d in skins_dir.iterdir() if d.is_dir())

        # 工程：project.json + files/ 源码，含用户替换过的素材
        if PROJECTS_DIR.is_dir():
            for d in PROJECTS_DIR.iterdir():
                if not d.is_dir() or not (d / "project.json").is_file():
                    continue
                counts["projects"] += 1
                for p in d.rglob("*"):
                    if not p.is_file():
                        continue
                    if _skip(p):
                        counts["skipped"] += 1
                        continue
                    zf.write(p, p.relative_to(DATA_DIR).as_posix())
                    counts["files"] += 1

        # 任务：译文与成品包；不带 work 解包目录
        if JOBS_DIR.is_dir():
            for d in JOBS_DIR.iterdir():
                if not d.is_dir() or not (d / "job.json").is_file():
                    continue
                counts["jobs"] += 1
                for name in ("job.json", "entries.json"):
                    src = d / name
                    if src.is_file() and not _skip(src):
                        zf.write(src, src.relative_to(DATA_DIR).as_posix())
                        counts["files"] += 1
                out = d / "out"
                if out.is_dir():
                    for p in out.rglob("*"):
                        if p.is_file() and not _skip(p):
                            zf.write(p, p.relative_to(DATA_DIR).as_posix())
                            counts["files"] += 1

        import json as _json
        zf.writestr(MANIFEST, _json.dumps({
            "app": "blockl10n",
            "format": 1,
            "created_at": time.time(),
            "counts": counts,
        }, ensure_ascii=False))

    tmp.replace(dest)
    return dest


def _prune(keep: int = 2) -> None:
    try:
        files = sorted(BACKUP_DIR.glob("blockl10n-*.zip"))
    except OSError:
        return
    for old in files[:-keep]:
        try:
            old.unlink()
        except OSError:
            pass


def _allowed(rel: str) -> bool:
    if rel in ("settings.json", "glossary.json"):
        return True
    return rel.startswith(("skins/", "projects/", "jobs/"))


def restore(zip_path: Path) -> dict:
    """把备份写回数据目录（同 id 覆盖，不删原有条目），返回统计。"""
    if not zipfile.is_zipfile(zip_path):
        raise ValueError("这不是一个有效的备份文件")

    root = DATA_DIR.resolve()
    meta: dict = {}
    restored = 0
    total = 0

    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        if len(infos) > MAX_ENTRIES:
            raise ValueError("备份内文件过多，已拒绝")
        for info in infos:
            if info.is_dir():
                continue
            total += info.file_size
            if total > MAX_RESTORE:
                raise ValueError("备份解压后超过 2 GB，已拒绝")
            name = safe_rel(info.filename)
            if not name or name == MANIFEST or not _allowed(name):
                continue
            target = (root / name).resolve()
            if not str(target).startswith(str(root)):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            restored += 1

        try:
            import json as _json
            meta = _json.loads(zf.read(MANIFEST).decode("utf-8", "ignore"))
        except Exception:
            meta = {}

    if not restored:
        raise ValueError("备份里没有可恢复的数据")

    return {
        "restored": restored,
        "manifest": {
            "created_at": meta.get("created_at"),
            "counts": meta.get("counts") or {},
        },
    }


def list_backups() -> list[dict]:
    items = []
    try:
        for p in sorted(BACKUP_DIR.glob("blockl10n-*.zip"), reverse=True):
            try:
                st = p.stat()
            except OSError:
                continue
            items.append({"name": p.name, "size": st.st_size, "time": st.st_mtime})
    except OSError:
        pass
    return items


def _has_data() -> bool:
    if any((DATA_DIR / x).is_file() for x in ("settings.json", "glossary.json")):
        return True
    for folder in ("jobs", "projects", "skins"):
        try:
            if any((DATA_DIR / folder).iterdir()):
                return True
        except OSError:
            continue
    return False


def startup_backup(version: str) -> dict:
    """版本变化时自动备份一次。首次启动（没有数据）不备份。"""
    info = {"previous": "", "created": None}
    try:
        previous = VERSION_STAMP.read_text(encoding="utf-8").strip()
    except OSError:
        previous = ""
    info["previous"] = previous

    if _has_data() and previous != version:
        try:
            created = build()
            info["created"] = created.name
            _prune(2)
        except Exception as exc:  # 备份失败不能挡住启动
            info["error"] = str(exc)

    try:
        VERSION_STAMP.write_text(version, encoding="utf-8")
    except OSError:
        pass
    return info


def dir_size(path: Path) -> int:
    total = 0
    try:
        for p in path.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


# ---------------------------------------------------------------- 存储诊断与清理
def _dir_size(path: Path) -> int:
    if not path.exists():
        return 0
    return dir_size(path)


def breakdown() -> dict:
    """把 data 目录拆成几块大小，设置页用来解释空间到底被什么占了。"""
    jobs_work = jobs_input = jobs_out = jobs_other = 0
    try:
        for d in JOBS_DIR.iterdir():
            if not d.is_dir():
                continue
            jobs_work += _dir_size(d / "work")
            jobs_input += _dir_size(d / "input")
            jobs_out += _dir_size(d / "out")
            job_total = _dir_size(d)
            jobs_other += max(0, job_total - _dir_size(d / "work")
                              - _dir_size(d / "input") - _dir_size(d / "out"))
    except OSError:
        pass
    sizes = {
        "jobs_work": jobs_work,
        "jobs_input": jobs_input,
        "jobs_out": jobs_out,
        "jobs_json": jobs_other,
        "projects": _dir_size(PROJECTS_DIR),
        "skins": _dir_size(DATA_DIR / "skins"),
        "backups": _dir_size(BACKUP_DIR),
    }
    total = dir_size(DATA_DIR)
    sizes["other"] = max(0, total - sum(sizes.values()))
    sizes["total"] = total
    return sizes


def purge_work() -> dict:
    """删掉所有任务的解包目录（jobs/*/work）。

    源包还在 jobs/*/input 里，之后要重新打包会自动重新解包，
    所以删这个目录不影响译文、成品下载，也不影响再次打包。
    """
    freed = 0
    count = 0
    try:
        folders = list(JOBS_DIR.iterdir())
    except OSError:
        folders = []
    for d in folders:
        if not d.is_dir():
            continue
        work = d / "work"
        inp = d / "input"
        has_input = inp.is_dir() and any(p.is_file() for p in inp.iterdir())
        if not has_input or not work.is_dir():
            continue
        size = _dir_size(work)
        rmtree_force(work)
        if not work.exists():
            freed += size
            count += 1
    return {"freed": freed, "count": count}


def purge_backups(keep: int = 1) -> dict:
    """只保留最新的 keep 份自动备份，其余删除。"""
    freed = 0
    count = 0
    try:
        files = sorted(BACKUP_DIR.glob("blockl10n-*.zip"), key=lambda p: p.stat().st_mtime)
    except OSError:
        files = []
    for old in files[:-keep]:
        try:
            size = old.stat().st_size
            old.unlink()
            freed += size
            count += 1
        except OSError:
            pass
    return {"freed": freed, "count": count}


def purge_temp() -> dict:
    """清掉导出/导入备份时留在临时目录里的残余文件（只删自己的 tmp*.zip / *.part）。"""
    freed = 0
    count = 0
    tmp_dir = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    candidates = []
    try:
        candidates.extend(
            p for p in tmp_dir.iterdir()
            if p.is_file() and p.name.startswith("tmp") and p.name.endswith((".zip", ".part"))
        )
    except OSError:
        pass
    try:
        candidates.extend(p for p in BACKUP_DIR.glob("*.part") if p.is_file())
    except OSError:
        pass
    now = time.time()
    for p in candidates:
        try:
            if now - p.stat().st_mtime < 60:
                continue
            size = p.stat().st_size
            p.unlink()
            freed += size
            count += 1
        except OSError:
            pass
    return {"freed": freed, "count": count}


def cleanup(what: str) -> dict:
    if what == "work":
        res = purge_work()
    elif what == "backups":
        res = purge_backups(keep=1)
    elif what == "temp":
        res = purge_temp()
    elif what == "all":
        res = {"freed": 0, "count": 0}
        for part in ("work", "backups", "temp"):
            one = cleanup(part)
            res["freed"] += one["freed"]
            res["count"] += one["count"]
    else:
        raise ValueError("未知的清理项")
    res["sizes"] = breakdown()
    return res
