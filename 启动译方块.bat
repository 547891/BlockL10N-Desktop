@echo off
chcp 65001 >nul
title 译方块 BLOCKL10N
cd /d "%~dp0"

REM 找 Python（优先 py 启动器）
set PY=python
where py >nul 2>nul && set PY=py
%PY% -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>nul
if errorlevel 1 (
  echo.
  echo  [!] 未找到 Python 3.10 或更高版本。
  echo      请到 https://www.python.org/downloads/ 安装，
  echo      安装时勾选 "Add Python to PATH"，然后重新双击本文件。
  echo.
  pause
  exit /b 1
)

REM 首次运行创建独立运行环境
if not exist ".venv\Scripts\python.exe" (
  echo  首次运行，正在创建运行环境（约十几秒）…
  %PY% -m venv .venv
  if errorlevel 1 (
    echo  [!] 创建运行环境失败，请检查磁盘空间后重试。
    pause
    exit /b 1
  )
)

set VPY=.venv\Scripts\python.exe

REM 安装/补齐依赖（装过会秒过）
"%VPY%" -m pip install --quiet --disable-pip-version-check ^
  -i https://pypi.tuna.tsinghua.edu.cn/simple ^
  -r requirements.txt >nul 2>nul

echo.
echo  译方块 BLOCKL10N 启动中，浏览器将自动打开 http://127.0.0.1:8765
echo  关闭本窗口即可停止服务。数据保存在本目录的 data 文件夹。
echo.
"%VPY%" app.py
pause
