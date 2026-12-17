"""译方块 BLOCKL10N · 本地服务入口

运行：python app.py
浏览器会自动打开 http://127.0.0.1:8765
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
import threading
import time
import webbrowser
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask

from core import backup as backupmod
from core.ai import AIClient, AIError, diagnose
from core.config import (
    BUILTIN_GLOSSARY, get_glossary, get_settings, public_settings,
    save_glossary, save_settings,
)
from core.creator import KINDS, ProjectManager
from core.skin import SkinManager
from core.skin import templates as skin_templates
from core.jobs import JobManager
from core.util import APP_DIR, DATA_DIR, RES_DIR, read_json

VERSION = "1.7.27"


@asynccontextmanager
async def lifespan(instance: FastAPI):
    # 启动时清掉上次异常退出留下的半成品临时文件
    try:
        backupmod.purge_temp()
    except Exception:
        pass
    # 版本号变了就先留一份自动备份，再让新版本接管
    instance.state.boot_backup = backupmod.startup_backup(VERSION)
    yield


app = FastAPI(title="译方块 BLOCKL10N", version=VERSION, lifespan=lifespan)
jobs = JobManager()
projects = ProjectManager()
skins = SkinManager()
STATIC = RES_DIR / "static"


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    return JSONResponse(status_code=500, content={"detail": str(exc)})


def _bad(msg: str, code: int = 400):
    raise HTTPException(status_code=code, detail=msg)


# ---------------------------------------------------------------- meta
@app.get("/api/meta")
def meta():
    s = get_settings()
    return {
        "version": VERSION,
        "name": "译方块 BLOCKL10N",
        "kinds": KINDS,
        "defaults": {k: v for k, v in s.items() if k not in ("api_key",)},
        "builtin_terms": len(BUILTIN_GLOSSARY),
        "upgraded": getattr(app.state, "boot_backup", None),
    }


# ---------------------------------------------------------------- settings
@app.get("/api/settings")
def api_get_settings():
    return public_settings()


@app.post("/api/settings")
def api_save_settings(payload: dict):
    patch = {}
    for key in ("base_url", "model", "temperature", "max_tokens", "timeout",
                "concurrency", "batch_chars", "review_pass", "auto_glossary",
                "json_mode", "target_lang", "extra_prompt"):
        if key in payload:
            patch[key] = payload[key]
    if payload.get("api_key"):
        patch["api_key"] = str(payload["api_key"]).strip()
    if payload.get("clear_key"):
        patch["api_key"] = ""
    save_settings(patch)
    return public_settings()


@app.post("/api/settings/test")
def api_test_settings(payload: dict | None = None):
    cfg = get_settings()
    if payload:
        for key in ("base_url", "model", "temperature", "max_tokens", "timeout", "json_mode"):
            if payload.get(key) not in (None, ""):
                cfg[key] = payload[key]
        if payload.get("api_key"):
            cfg["api_key"] = payload["api_key"]
    client = AIClient(cfg)
    try:
        result = client.test()
        result["detail"] = client.last_diag or None
        return result
    except AIError as exc:
        return {
            "ok": False,
            "message": str(exc),
            "detail": exc.detail or client.last_diag or None,
        }
    except Exception as exc:
        return {"ok": False, "message": f"连接失败：{exc}", "detail": client.last_diag or None}


@app.post("/api/diagnose")
def api_diagnose(payload: dict | None = None):
    """逐层自检：DNS / TCP / TLS / 模型接口 / 对话接口。"""
    cfg = dict(get_settings())
    payload = payload or {}
    for key in ("base_url", "api_key", "model"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            cfg[key] = value.strip()
    try:
        return diagnose(cfg)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "endpoint": "", "steps": [
            {"name": "自检", "ok": False, "note": f"执行失败：{exc}", "ms": 0}
        ]}


@app.get("/api/glossary")
def api_glossary():
    return {"custom": get_glossary(), "builtin": BUILTIN_GLOSSARY}


@app.post("/api/glossary")
def api_save_glossary(payload: dict):
    items = payload.get("items")
    if not isinstance(items, list):
        _bad("术语表格式不正确")
    return {"custom": save_glossary(items)}


# ---------------------------------------------------------------- jobs
@app.post("/api/jobs")
async def api_create_job(file: UploadFile = File(...), target_lang: str = Form("zh_CN")):
    filename = file.filename or "upload.zip"
    suffix = Path(filename).suffix.lower()
    if suffix not in {".jar", ".zip", ".mcpack", ".mcaddon", ".mcworld", ".mctemplate", ".mrpack"}:
        _bad("仅支持 .jar / .zip / .mcpack / .mcaddon / .mcworld / .mctemplate / .mrpack")
    fd, tmp_name = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        with open(tmp, "wb") as f:
            while chunk := await file.read(1024 * 1024):
                f.write(chunk)
        if tmp.stat().st_size > 1_200_000_000:
            _bad("文件超过 1.2GB")
        job = await run_in_threadpool(jobs.create, tmp, filename, target_lang)
        return job
    except ValueError as exc:
        _bad(str(exc))
    finally:
        if tmp.exists():
            tmp.unlink()
        await file.close()


@app.get("/api/jobs")
def api_list_jobs():
    return {"items": jobs.list_jobs()}


@app.get("/api/jobs/{jid}")
def api_get_job(jid: str):
    try:
        return jobs.public(jid)
    except KeyError:
        _bad("任务不存在", 404)


@app.delete("/api/jobs/{jid}")
def api_delete_job(jid: str):
    jobs.delete(jid)
    return {"ok": True}


@app.get("/api/jobs/{jid}/entries")
def api_entries(jid: str, offset: int = 0, limit: int = 80, q: str = "", status: str = ""):
    try:
        return jobs.entries_page(jid, max(0, offset), min(max(1, limit), 300), q, status)
    except KeyError:
        _bad("任务不存在", 404)


@app.patch("/api/jobs/{jid}/entries/{eid}")
def api_edit_entry(jid: str, eid: str, payload: dict):
    try:
        return jobs.update_entry(jid, eid, str(payload.get("text", "")))
    except KeyError:
        _bad("条目不存在", 404)


@app.post("/api/jobs/{jid}/translate")
def api_translate(jid: str, payload: dict | None = None):
    try:
        return jobs.translate(jid, payload or {})
    except KeyError:
        _bad("任务不存在", 404)
    except ValueError as exc:
        _bad(str(exc))


@app.post("/api/jobs/{jid}/cancel")
def api_cancel(jid: str):
    try:
        return jobs.cancel(jid)
    except KeyError:
        _bad("任务不存在", 404)


@app.post("/api/jobs/{jid}/pack")
async def api_pack(jid: str):
    try:
        return await run_in_threadpool(jobs.pack, jid)
    except KeyError:
        _bad("任务不存在", 404)
    except ValueError as exc:
        _bad(str(exc))


@app.get("/api/jobs/{jid}/download")
def api_download(jid: str):
    try:
        path = jobs.output_path(jid)
    except (KeyError, FileNotFoundError):
        _bad("尚未生成输出文件", 404)
    return FileResponse(path, filename=path.name, media_type="application/octet-stream")


@app.get("/api/jobs/{jid}/download/{fname}")
def api_download_named(jid: str, fname: str):
    """文件名写进 URL：WebView 拿不到 Content-Disposition 时也能从地址猜出真实扩展名。"""
    return api_download(jid)


# ---------------------------------------------------------------- projects
@app.post("/api/projects")
async def api_create_project(payload: dict):
    try:
        return await run_in_threadpool(projects.create, payload)
    except ValueError as exc:
        _bad(str(exc))


@app.post("/api/projects/{pid}/begin")
def api_project_begin(pid: str):
    """上传完创建时的素材后再触发规划，保证 Steve 规划时能看到素材。"""
    try:
        return projects.begin_plan(pid)
    except KeyError:
        _bad("项目不存在", 404)
    except ValueError as exc:
        _bad(str(exc))


@app.get("/api/projects")
def api_list_projects():
    return {"items": projects.list_projects()}


@app.get("/api/projects/{pid}")
def api_get_project(pid: str):
    try:
        return projects.public(pid)
    except KeyError:
        _bad("项目不存在", 404)


@app.delete("/api/projects/{pid}")
def api_delete_project(pid: str):
    projects.delete(pid)
    return {"ok": True}


@app.get("/api/projects/{pid}/files")
def api_project_files(pid: str):
    try:
        return {"items": projects.files(pid)}
    except KeyError:
        _bad("项目不存在", 404)


@app.get("/api/projects/{pid}/file")
def api_read_file(pid: str, path: str):
    try:
        return {"path": path, "content": projects.read_file(pid, path)}
    except KeyError:
        _bad("文件不存在", 404)
    except ValueError as exc:
        _bad(str(exc))


@app.put("/api/projects/{pid}/file")
def api_write_file(pid: str, payload: dict):
    try:
        return projects.write_file(pid, str(payload.get("path", "")), str(payload.get("content", "")))
    except KeyError:
        _bad("项目不存在", 404)
    except ValueError as exc:
        _bad(str(exc))


@app.delete("/api/projects/{pid}/file")
def api_delete_file(pid: str, path: str):
    try:
        projects.delete_file(pid, path)
    except KeyError:
        _bad("项目不存在", 404)
    except ValueError as exc:
        _bad(str(exc))
    return {"ok": True}


@app.post("/api/projects/{pid}/asset")
async def api_upload_asset(pid: str, path: str = Form(...), file: UploadFile = File(...)):
    fd, tmp_name = tempfile.mkstemp(suffix=Path(file.filename or "").suffix)
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        with open(tmp, "wb") as f:
            while chunk := await file.read(1024 * 1024):
                f.write(chunk)
        return await run_in_threadpool(projects.save_asset, pid, path, tmp)
    except ValueError as exc:
        _bad(str(exc))
    finally:
        if tmp.exists():
            tmp.unlink()
        await file.close()


@app.get("/api/projects/{pid}/raw")
def api_project_raw(pid: str, path: str):
    try:
        p, mime = projects.raw_path(pid, path)
    except KeyError:
        _bad("文件不存在", 404)
    except ValueError as exc:
        _bad(str(exc))
    if mime in ("text/html", "application/xhtml+xml", "image/svg+xml"):
        mime = "text/plain"
    return FileResponse(p, media_type=mime, headers={
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })


@app.post("/api/projects/{pid}/pack")
def api_project_pack(pid: str):
    try:
        return projects.pack(pid)
    except KeyError:
        _bad("项目不存在", 404)
    except ValueError as exc:
        _bad(str(exc))


@app.get("/api/projects/{pid}/download")
def api_project_download(pid: str):
    try:
        path = projects.output_path(pid)
    except KeyError:
        _bad("项目不存在", 404)
    except ValueError as exc:
        _bad(str(exc))
    return FileResponse(path, filename=path.name, media_type="application/octet-stream")


@app.get("/api/projects/{pid}/download/{fname}")
def api_project_download_named(pid: str, fname: str):
    """同上：文件名进 URL，避免安卓端下载被猜成 download.bin。"""
    return api_project_download(pid)


# ---------------------------------------------------------------- 规划模式
@app.post("/api/projects/{pid}/plan/chat")
async def api_plan_chat(pid: str, payload: dict):
    try:
        return await run_in_threadpool(projects.chat, pid, str(payload.get("text", "")))
    except KeyError:
        _bad("项目不存在", 404)
    except AIError as exc:
        _bad(str(exc), 502)
    except ValueError as exc:
        _bad(str(exc))


@app.put("/api/projects/{pid}/plan")
async def api_plan_save(pid: str, payload: dict):
    try:
        return await run_in_threadpool(projects.save_plan, pid, payload)
    except KeyError:
        _bad("项目不存在", 404)
    except (ValueError, AIError) as exc:
        _bad(str(exc))


@app.post("/api/projects/{pid}/build")
async def api_project_build(pid: str, payload: dict | None = None):
    payload = payload or {}
    try:
        return await run_in_threadpool(
            projects.build, pid, str(payload.get("extra", "")),
            str(payload.get("label", "")), str(payload.get("mode", "fast")),
        )
    except KeyError:
        _bad("项目不存在", 404)
    except ValueError as exc:
        _bad(str(exc))


@app.post("/api/projects/{pid}/modify")
async def api_project_modify(pid: str, payload: dict):
    try:
        return await run_in_threadpool(
            projects.modify, pid, str(payload.get("text", "")), str(payload.get("mode", "fast")),
        )
    except KeyError:
        _bad("项目不存在", 404)
    except ValueError as exc:
        _bad(str(exc))


@app.post("/api/projects/{pid}/version")
def api_project_version(pid: str, payload: dict):
    try:
        return projects.switch_version(pid, int(payload.get("v") or 0))
    except KeyError:
        _bad("项目不存在", 404)
    except (ValueError, TypeError) as exc:
        _bad(str(exc))


@app.post("/api/projects/{pid}/retarget")
async def api_project_retarget(pid: str, payload: dict):
    try:
        return await run_in_threadpool(
            projects.retarget, pid, payload.get("mc_version"), payload.get("framework"),
        )
    except KeyError:
        _bad("项目不存在", 404)
    except ValueError as exc:
        _bad(str(exc))


@app.get("/api/projects/{pid}/validate")
def api_project_validate(pid: str):
    try:
        return projects.validate(pid)
    except KeyError:
        _bad("项目不存在", 404)


@app.get("/api/projects/{pid}/source")
def api_project_source(pid: str):
    try:
        path = projects.source_path(pid)
    except KeyError:
        _bad("项目不存在", 404)
    except ValueError as exc:
        _bad(str(exc))
    return FileResponse(path, filename=path.name, media_type="application/zip")


@app.get("/api/projects/{pid}/materials")
def api_project_materials(pid: str):
    try:
        return {"items": projects.materials(pid)}
    except KeyError:
        _bad("项目不存在", 404)


@app.post("/api/projects/{pid}/material")
async def api_project_material(pid: str, file: UploadFile = File(...)):
    fd, tmp_name = tempfile.mkstemp(suffix=Path(file.filename or "").suffix)
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        with open(tmp, "wb") as f:
            while chunk := await file.read(1024 * 1024):
                f.write(chunk)
        return await run_in_threadpool(projects.add_material, pid, file.filename or "asset", tmp)
    except KeyError:
        _bad("项目不存在", 404)
    except ValueError as exc:
        _bad(str(exc))
    finally:
        if tmp.exists():
            tmp.unlink()
        await file.close()


@app.delete("/api/projects/{pid}/material")
def api_project_material_del(pid: str, name: str):
    try:
        projects.delete_material(pid, name)
    except KeyError:
        _bad("项目不存在", 404)
    except ValueError as exc:
        _bad(str(exc))
    return {"ok": True}



# ---------------------------------------------------------------- models
@app.post("/api/models")
def api_models(payload: dict | None = None):
    """按当前（或临时传入的）地址与密钥拉取可用模型列表。"""
    payload = payload or {}
    cfg = dict(get_settings())
    for key in ("base_url", "api_key"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            cfg[key] = value.strip()
    try:
        items = AIClient(cfg).list_models()
    except AIError as exc:
        _bad(str(exc))
        return {"items": []}
    return {"items": items, "count": len(items), "current": get_settings().get("model", "")}


# ---------------------------------------------------------------- skins
@app.get("/api/skins/templates")
def api_skin_templates():
    return {"items": skin_templates()}


@app.get("/api/skins")
def api_list_skins():
    return {"items": skins.list()}


@app.post("/api/skins")
async def api_create_skin(payload: dict):
    try:
        return await run_in_threadpool(skins.create, payload)
    except ValueError as exc:
        _bad(str(exc))


@app.post("/api/skins/import")
async def api_import_skin(file: UploadFile = File(...), name: str = Form("")):
    raw = await file.read()
    if len(raw) > 8 * 1024 * 1024:
        _bad("文件过大，皮肤 PNG 应在 1 MB 以内")
    try:
        return await run_in_threadpool(skins.import_png, raw, name)
    except ValueError as exc:
        _bad(str(exc))


@app.get("/api/skins/{sid}")
def api_get_skin(sid: str):
    try:
        return skins.public(sid)
    except KeyError:
        _bad("皮肤不存在", 404)


@app.get("/api/skins/{sid}/png")
def api_skin_png(sid: str, download: int = 0):
    try:
        info = skins.public(sid)
    except KeyError:
        _bad("皮肤不存在", 404)
        return Response(status_code=404)
    path = skins._png_path(sid)
    if not path.exists():
        _bad("皮肤还没有图片", 404)
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    if download:
        name = (info.get("name") or "skin").replace("/", "_")
        headers["Content-Disposition"] = (
            'attachment; filename="%s.png"; filename*=UTF-8\'\'%s.png' % (sid, quote(name))
        )
    return FileResponse(path, media_type="image/png", headers=headers)


@app.post("/api/skins/{sid}/retouch")
async def api_skin_retouch(sid: str, payload: dict):
    """AI 在现有像素画布上做局部二次修改。"""
    try:
        return await run_in_threadpool(skins.retouch, sid, str(payload.get("text", "")))
    except KeyError:
        _bad("皮肤不存在", 404)
    except ValueError as exc:
        _bad(str(exc))
    except AIError as exc:
        _bad(str(exc), 502)


@app.put("/api/skins/{sid}/png")
def api_save_skin_png(sid: str, payload: dict):
    try:
        return skins.save_png(sid, payload.get("image", ""), payload.get("name"))
    except KeyError:
        _bad("皮肤不存在", 404)
    except ValueError as exc:
        _bad(str(exc))


@app.post("/api/skins/{sid}/duplicate")
def api_duplicate_skin(sid: str):
    try:
        return skins.duplicate(sid)
    except KeyError:
        _bad("皮肤不存在", 404)


@app.delete("/api/skins/{sid}")
def api_delete_skin(sid: str):
    skins.delete(sid)
    return {"ok": True}


# ---------------------------------------------------------------- 备份 / 存储
@app.get("/api/storage")
def api_storage():
    """设置页展示：数据在哪、占多大、各分类占多少、自动备份列表。"""
    sizes = backupmod.breakdown()
    return {
        "data_dir": str(DATA_DIR),
        "size": sizes["total"],
        "sizes": sizes,
        "jobs": len(jobs.states),
        "projects": len(projects.states),
        "skins": len(skins.list()),
        "backups": backupmod.list_backups()[:6],
        "boot": getattr(app.state, "boot_backup", None),
    }


@app.post("/api/storage/cleanup")
def api_storage_cleanup(payload: dict | None = None):
    """清理占空间的大头：任务解包缓存 / 旧自动备份 / 临时文件。"""
    what = str((payload or {}).get("what") or "").strip().lower()
    try:
        return {"ok": True, **backupmod.cleanup(what)}
    except ValueError as exc:
        _bad(str(exc))


@app.get("/api/backup")
def api_backup():
    fd, tmp_name = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    dest = Path(tmp_name)
    try:
        backupmod.build(dest=dest)
    except Exception as exc:
        try:
            dest.unlink()
        except OSError:
            pass
        _bad(f"备份失败：{exc}", 500)
        return Response(status_code=500)
    name = "BlockL10N-backup-%s.zip" % time.strftime("%Y%m%d-%H%M")
    # 响应发完就删临时文件，否则每导出一次都在缓存目录留一份完整备份
    return FileResponse(dest, filename=name, media_type="application/zip",
                        background=BackgroundTask(lambda: dest.unlink(missing_ok=True)))


@app.post("/api/backup/restore")
async def api_restore_backup(file: UploadFile = File(...)):
    suffix = Path(file.filename or "backup.zip").suffix or ".zip"
    fd, tmp_name = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        with open(tmp, "wb") as f:
            while chunk := await file.read(1024 * 1024):
                f.write(chunk)
        if tmp.stat().st_size > 512 * 1024 * 1024:
            _bad("备份文件超过 512 MB")
        info = await run_in_threadpool(backupmod.restore, tmp)
        jobs.reload()
        projects.reload()
        skins.reload()
        return {"ok": True, **info}
    except ValueError as exc:
        _bad(str(exc))
    except zipfile.BadZipFile:
        _bad("这不是一个有效的 zip 备份")
    finally:
        if tmp.exists():
            tmp.unlink()
        await file.close()


@app.get("/api/backups/{name}")
def api_backup_file(name: str):
    if "/" in name or "\\" in name or ".." in name or not name.endswith(".zip"):
        _bad("文件名不合法")
    for item in backupmod.list_backups():
        if item["name"] == name:
            return FileResponse(backupmod.BACKUP_DIR / name, filename=name,
                                media_type="application/zip")
    _bad("备份不存在", 404)


# ---------------------------------------------------------------- static
@app.middleware("http")
async def _ui_no_cache(request: Request, call_next):
    """首页与静态资源禁止 WebView/浏览器缓存，避免升级版本后仍加载旧 JS/CSS。"""
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


@app.get("/")
def index():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    html = re.sub(
        r'((?:src|href)="/static/[^"]+)"',
        lambda m: f'{m.group(1)}?v={VERSION}"',
        html,
    )
    return HTMLResponse(html, headers={"Cache-Control": "no-store, max-age=0"})


@app.get("/favicon.svg")
def favicon():
    return FileResponse(STATIC / "favicon.svg",
                        headers={"Cache-Control": "no-store, max-age=0"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")


def main():
    parser = argparse.ArgumentParser(description="译方块 BLOCKL10N")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    # 控制台编码兜底（部分 Windows/wine 环境不是 UTF-8，中文打印会崩）
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    if not args.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(f"http://127.0.0.1:{args.port}")).start()

    print(f"\n  译方块 BLOCKL10N  v{VERSION}")
    print(f"  → http://{args.host}:{args.port}\n")
    import uvicorn
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
