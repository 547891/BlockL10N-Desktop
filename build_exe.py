"""把译方块打包成单个 Windows exe。

用法（在本文件夹，Windows + Python 3.10+）:
    python build_exe.py

产出: dist/译方块.exe
- 单文件，双击即用，自动打开浏览器（http://127.0.0.1:8765）
- 数据（任务/工程/设置）保存在 exe 旁边的 data 文件夹
- 打包器会自动安装 PyInstaller（用清华镜像）
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple"


def run(cmd: list[str]) -> None:
    print(">", " ".join(cmd))
    subprocess.check_call(cmd)


def main() -> None:
    if sys.platform != "win32":
        print("[!] Windows 的 .exe 只能在 Windows 上打包（PyInstaller 不支持跨平台）。")
        print("    请把整个文件夹拷到 Windows 电脑上再运行本脚本。")
        raise SystemExit(1)
    if sys.version_info < (3, 10):
        print("[!] 需要 Python 3.10+")
        raise SystemExit(1)

    run([sys.executable, "-m", "pip", "install", "-q",
         "--disable-pip-version-check", "-i", MIRROR, "pyinstaller>=6.0"])

    name = "译方块"
    args = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--onefile",
        "--name", name,
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(ROOT / "build"),
        "--specpath", str(ROOT / "build"),
        # 只读资源打进包里（core 代码 + 前端页面）
        "--add-data", f"{ROOT / 'core'};core",
        "--add-data", f"{ROOT / 'static'};static",
        "--hidden-import", "uvicorn.logging",
        "--hidden-import", "uvicorn.loops.auto",
        "--hidden-import", "uvicorn.protocols.http.auto",
        "--hidden-import", "uvicorn.protocols.websockets.auto",
        "--hidden-import", "uvicorn.lifespan.on",
        str(ROOT / "app.py"),
    ]
    run(args)
    out = ROOT / "dist" / f"{name}.exe"
    if out.exists():
        size = out.stat().st_size / 1024 / 1024
        print(f"\n完成 → dist/{name}.exe（约 {size:.0f} MB）")
        print("首次运行会在 exe 旁生成 data 文件夹；杀毒软件若拦截，选「允许」即可"
              "（PyInstaller 单文件常被误报）。")
    else:
        print("\n[!] 没有找到产物，请把上方报错发给我。")


if __name__ == "__main__":
    main()
