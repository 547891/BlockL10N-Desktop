"""翻译任务管理：解包、扫描、翻译、回写、重打包。"""
from __future__ import annotations

import json
import shutil
import threading
import time
import traceback
import zipfile
from pathlib import Path

from .config import get_settings, merged_glossary
from .scanner import Entry, FileTask, Scanner, write_translations
from .translator import TranslationEngine
from .util import (
    JOBS_DIR, build_zip_from_dir, extract_zip, human_size, new_id, now_ts,
    read_json, read_text, safe_name, write_json,
)

ALLOWED_EXT = {".jar", ".zip", ".mcpack", ".mcaddon", ".mcworld", ".mctemplate", ".mrpack"}
MARKER_NAMES = ("level.dat", "manifest.json", "world_icon.jpeg", "db", "pack.mcmeta")


def _content_root(work: Path) -> Path:
    """压缩包外面多套了一层文件夹时，以里面那层为根打包，否则游戏认不出。"""
    try:
        items = [p for p in work.iterdir() if p.name != "__MACOSX"]
    except OSError:
        return work
    if len(items) == 1 and items[0].is_dir():
        inner = items[0]
        if any((inner / name).exists() for name in MARKER_NAMES):
            return inner
    return work


class JobManager:
    def __init__(self):
        self.lock = threading.RLock()
        self.states: dict[str, dict] = {}
        self._load_all()

    # ------------------------------------------------------------ storage
    def _job_dir(self, jid: str) -> Path:
        return JOBS_DIR / jid

    def _alive(self, st: dict) -> bool:
        """任务是否仍在管理器里（删除后后台线程不能再把目录写回来）。"""
        return self.states.get(st["job"]["id"]) is st

    def _persist(self, st: dict) -> None:
        with self.lock:
            if not self._alive(st):
                return
            jid = st["job"]["id"]
            st["job"]["updated_at"] = now_ts()
            write_json(self._job_dir(jid) / "job.json", st["job"])
            write_json(
                self._job_dir(jid) / "entries.json",
                [e.to_dict() for f in st["files"] for e in f.entries],
            )

    def _load_all(self) -> None:
        for d in sorted(JOBS_DIR.iterdir(), reverse=True):
            jf = d / "job.json"
            if not jf.is_file():
                continue
            try:
                job = read_json(jf, {})
                files = []
                by_id = {}
                for fm in job.get("files", []):
                    ft = FileTask(fm["id"], fm["src"], fm["out"], fm["fmt"], fm.get("note", ""))
                    files.append(ft)
                    by_id[ft.id] = ft
                for em in read_json(d / "entries.json", []) or []:
                    ft = by_id.get(em.get("fid"))
                    if not ft:
                        continue
                    ft.entries.append(Entry(
                        em["id"], em["fid"], em.get("path"), em.get("src", ""), em.get("dst", ""),
                        em.get("status", "pending"), em.get("note", ""), em.get("kind", "text"),
                    ))
                if job.get("status") in ("translating", "packing", "scanning"):
                    job["status"] = "ready"
                    job.setdefault("log", []).append(
                        {"t": now_ts(), "msg": "服务重启，任务已中断，可重新开始翻译", "level": "warn"}
                    )
                self.states[job["id"]] = {"job": job, "files": files, "cancel": threading.Event()}
                self._recount(self.states[job["id"]])
                self._drop_work_if_source_kept(d)
            except Exception:
                continue

    def reload(self) -> None:
        """从磁盘重新载入（导入备份后用）。"""
        with self.lock:
            self.states.clear()
            self._load_all()

    # ------------------------------------------------------------ create
    def create(self, tmp_file: Path, filename: str, target_lang: str = "zh_CN") -> dict:
        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_EXT:
            raise ValueError(f"不支持的文件类型 {ext}，请上传 .jar / .zip / .mcpack / .mcaddon / .mcworld / .mctemplate / .mrpack")
        if not zipfile.is_zipfile(tmp_file):
            raise ValueError("文件不是有效的压缩包（jar/zip/mcpack 本质都是 zip）")

        jid = new_id("j_")
        jdir = self._job_dir(jid)
        (jdir / "work").mkdir(parents=True, exist_ok=True)
        (jdir / "out").mkdir(parents=True, exist_ok=True)
        archive = jdir / "input" / safe_name(filename)
        archive.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(tmp_file), archive)

        extract_zip(archive, jdir / "work")
        scan = Scanner(jdir / "work", archive).run()
        total_chars = sum(len(e.src) for e in scan.entries)

        job = {
            "id": jid,
            "name": scan.name or Path(filename).stem,
            "filename": safe_name(filename),
            "size": archive.stat().st_size,
            "edition": scan.edition,
            "kind": scan.kind,
            "status": "ready",
            "created_at": now_ts(),
            "updated_at": now_ts(),
            "target_lang": target_lang,
            "stats": {
                "total": len(scan.entries),
                "done": 0,
                "failed": 0,
                "chars": total_chars,
                "files": len([f for f in scan.files if f.entries]),
            },
            "options": {},
            "warnings": scan.warnings,
            "log": [{
                "t": now_ts(),
                "msg": f"解包完成：{len(scan.files)} 个文件，提取 {len(scan.entries)} 条文本，{total_chars:,} 字符",
                "level": "ok",
            }],
            "output": None,
            "auto_terms": [],
            "meta": scan.meta,
            "files": [f.to_dict() for f in scan.files],
        }
        st = {"job": job, "files": scan.files, "cancel": threading.Event()}
        with self.lock:
            self.states[jid] = st
            self._persist(st)
        return self.public(jid)

    # ------------------------------------------------------------ views
    def public(self, jid: str) -> dict:
        st = self.states.get(jid)
        if not st:
            raise KeyError("任务不存在")
        job = dict(st["job"])
        stats = job.get("stats", {})
        total = stats.get("total", 0) or 0
        done = stats.get("done", 0) or 0
        job["progress"] = round(done / total * 100, 1) if total else 0
        job["running"] = job.get("status") in ("translating", "packing")
        job["file_count"] = len(job.get("files", []))
        job["files"] = job.get("files", [])
        job["log"] = job.get("log", [])[-120:]
        job["output_name"] = Path(job["output"]).name if job.get("output") else None
        return job

    def list_jobs(self) -> list[dict]:
        out = []
        for jid in sorted(self.states, key=lambda x: self.states[x]["job"].get("created_at", 0), reverse=True):
            st = self.states[jid]
            j = dict(st["job"])
            j.pop("files", None)
            j.pop("log", None)
            stats = j.get("stats", {})
            j["progress"] = round(stats.get("done", 0) / stats["total"] * 100, 1) if stats.get("total") else 0
            j["output_name"] = Path(j["output"]).name if j.get("output") else None
            j["file_count"] = st["job"].get("stats", {}).get("files", 0)
            out.append(j)
        return out

    def state(self, jid: str) -> dict:
        st = self.states.get(jid)
        if not st:
            raise KeyError("任务不存在")
        return st

    def entries_page(self, jid: str, offset: int = 0, limit: int = 80, q: str = "", status: str = "") -> dict:
        st = self.state(jid)
        items = [e for f in st["files"] for e in f.entries]
        if q:
            ql = q.lower()
            items = [e for e in items if ql in e.src.lower() or ql in (e.dst or "").lower() or ql in str(e.path).lower()]
        if status:
            wanted = {x.strip() for x in status.split(",") if x.strip()}
            items = [e for e in items if e.status in wanted]
        total = len(items)
        counts = {}
        for f in st["files"]:
            for e in f.entries:
                counts[e.status] = counts.get(e.status, 0) + 1
        page = items[offset: offset + limit]
        files = {f.id: f.src for f in st["files"]}
        return {
            "total": total,
            "offset": offset,
            "limit": limit,
            "counts": counts,
            "items": [
                {**e.to_dict(), "file": files.get(e.fid, "")}
                for e in page
            ],
        }

    def update_entry(self, jid: str, eid: str, text: str) -> dict:
        st = self.state(jid)
        for f in st["files"]:
            for e in f.entries:
                if e.id == eid:
                    e.dst = text
                    e.status = "edited" if text else "pending"
                    e.note = "手动修改"
                    self._recount(st)
                    self._persist(st)
                    return e.to_dict()
        raise KeyError("条目不存在")

    def _recount(self, st: dict) -> None:
        entries = [e for f in st["files"] for e in f.entries]
        stats = st["job"]["stats"]
        stats["total"] = len(entries)
        stats["done"] = sum(1 for e in entries if e.status in ("done", "edited"))
        stats["failed"] = sum(1 for e in entries if e.status == "failed")

    # ------------------------------------------------------------ log/progress
    def _log(self, st: dict, msg: str, level: str = "info") -> None:
        with self.lock:
            if not self._alive(st):
                return
            st["job"].setdefault("log", []).append({"t": now_ts(), "msg": msg, "level": level})
            st["job"]["log"] = st["job"]["log"][-400:]
            write_json(self._job_dir(st["job"]["id"]) / "job.json", st["job"])

    def _progress(self, st: dict, done: int, total: int, failed: int) -> None:
        with self.lock:
            if not self._alive(st):
                return
            st["job"]["stats"].update({"done": done, "failed": failed, "total": total})

    def _save_entries(self, st: dict) -> None:
        with self.lock:
            if not self._alive(st):
                return
            self._recount(st)
            write_json(
                self._job_dir(st["job"]["id"]) / "entries.json",
                [e.to_dict() for f in st["files"] for e in f.entries],
            )

    # ------------------------------------------------------------ translate
    def translate(self, jid: str, options: dict | None = None) -> dict:
        st = self.state(jid)
        if st["job"].get("status") == "translating":
            raise ValueError("任务正在翻译中")
        settings = get_settings()
        options = options or {}
        for key in ("review_pass", "auto_glossary", "concurrency", "batch_chars"):
            if key in options and options[key] is not None:
                settings[key] = options[key]
        st["cancel"].clear()
        st["job"]["status"] = "translating"
        st["job"]["output"] = None
        self._persist(st)

        all_entries = [e for f in st["files"] for e in f.entries]
        base_done = sum(1 for e in all_entries if e.status in ("done", "edited"))
        all_total = len(all_entries)
        ctx = {
            "name": st["job"]["name"],
            "edition": st["job"]["edition"],
            "kind": st["job"]["kind"],
            "entries": all_entries,
            "files": {f.id: f.src for f in st["files"]},
            "settings": settings,
            "glossary": merged_glossary(),
            "cancel": st["cancel"],
            "auto_terms": [],
            "log": lambda msg, level="info": self._log(st, msg, level),
            "progress": lambda d, t, f: self._progress(st, base_done + d, all_total, f),
            "save": lambda: self._save_entries(st),
        }

        def run():
            engine = TranslationEngine(ctx)
            try:
                engine.run()
                st["job"]["auto_terms"] = ctx.get("auto_terms", [])
                has_fail = st["job"]["stats"].get("failed", 0) > 0
                st["job"]["status"] = "cancelled" if st["cancel"].is_set() else ("translated" if not has_fail else "translated")
                if engine.fatal:
                    st["job"]["status"] = "error"
                    self._log(st, f"翻译失败：{engine.fatal}", "error")
                else:
                    self._log(st, "全部批次结束，可以打包或先手动校对译文", "ok")
            except Exception as exc:
                st["job"]["status"] = "error"
                self._log(st, f"翻译异常：{exc}", "error")
                self._log(st, traceback.format_exc()[-800:], "error")
            finally:
                self._save_entries(st)
                self._persist(st)

        threading.Thread(target=run, daemon=True, name=f"translate-{jid}").start()
        return self.public(jid)

    def cancel(self, jid: str) -> dict:
        st = self.state(jid)
        st["cancel"].set()
        self._log(st, "已请求停止，等待当前批次结束…", "warn")
        return self.public(jid)

    # ------------------------------------------------------------ pack
    def pack(self, jid: str) -> dict:
        st = self.state(jid)
        job = st["job"]
        if job.get("status") == "translating":
            raise ValueError("翻译尚未结束")
        job["status"] = "packing"
        self._persist(st)
        try:
            work = self._ensure_work(jid)
            errors: list[str] = []
            written = write_translations(st["files"], work, errors)
            self._ensure_bedrock_languages(work)
            out_name = f"{Path(job['filename']).stem}_zh_CN{Path(job['filename']).suffix}"
            out_path = self._job_dir(jid) / "out" / out_name
            build_zip_from_dir(_content_root(work), out_path, drop_signatures=True)
            job["output"] = str(out_path)
            job["output_size"] = out_path.stat().st_size
            job["status"] = "done"
            self._log(st, f"打包完成：{out_name}（{human_size(out_path.stat().st_size)}，写入 {len(written)} 个文件）", "ok")
            for err in errors[:5]:
                self._log(st, f"有文件未能写入，已保留原文：{err}", "warn")
            pending = sum(1 for f in st["files"] for e in f.entries if e.status == "pending")
            if pending:
                self._log(st, f"仍有 {pending} 条未翻译，输出包中保留原文", "warn")
            # 打包完就把解包目录删掉，能省接近一半空间；源包仍在 input 里，
            # 之后改完译文再打包会自动重新解包
            self._drop_work_if_source_kept(self._job_dir(jid))
        except Exception as exc:
            job["status"] = "error"
            self._log(st, f"打包失败：{exc}", "error")
        self._persist(st)
        return self.public(jid)

    def _drop_work_if_source_kept(self, jdir: Path) -> None:
        """删掉解包目录节省空间；只要源包还在，打包时会自动重新解包。"""
        work = jdir / "work"
        inp = jdir / "input"
        try:
            has_input = inp.is_dir() and any(p.is_file() for p in inp.iterdir())
        except OSError:
            has_input = False
        if has_input and work.is_dir():
            shutil.rmtree(work, ignore_errors=True)

    def _ensure_work(self, jid: str) -> Path:
        """返回可用的解包目录；之前为省空间删过的话，从源包重新解一遍。"""
        jdir = self._job_dir(jid)
        work = jdir / "work"
        if work.is_dir() and any(work.iterdir()):
            return work
        inp = jdir / "input"
        sources = sorted(p for p in inp.iterdir() if p.is_file()) if inp.is_dir() else []
        if not sources:
            raise ValueError("任务源包已清理，请重新上传原包后再打包")
        work.mkdir(parents=True, exist_ok=True)
        extract_zip(sources[0], work)
        return work

    def _ensure_bedrock_languages(self, work: Path) -> None:
        """Bedrock 资源包需要 languages.json 才会加载 zh_CN.lang。"""
        for lang_file in work.rglob("texts/zh_CN.lang"):
            texts_dir = lang_file.parent
            lj = texts_dir / "languages.json"
            data = read_json(lj, None) if lj.exists() else None
            if not isinstance(data, list):
                data = ["en_US"] if (texts_dir / "en_US.lang").exists() else []
            if "zh_CN" not in data:
                data.append("zh_CN")
                write_json(lj, data)

    # ------------------------------------------------------------ misc
    def delete(self, jid: str) -> None:
        with self.lock:
            st = self.states.pop(jid, None)
            if st:
                st["cancel"].set()
            shutil.rmtree(self._job_dir(jid), ignore_errors=True)

    def output_path(self, jid: str) -> Path:
        st = self.state(jid)
        out = st["job"].get("output")
        if not out or not Path(out).exists():
            raise KeyError("尚未生成输出文件")
        return Path(out)
