@echo off
chcp 65001 >nul
title 译方块 BLOCKL10N
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo.
  echo [错误] 没有找到 Python。
  echo 请到 https://www.python.org/downloads/ 安装 Python 3.10+，
  echo 安装时务必勾选 "Add Python to PATH"，然后重新双击本文件。
  echo.
  pause
  exit /b 1
)
echo 正在安装依赖（首次需要几十秒）...
python -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo [错误] 依赖安装失败，请检查网络后重试。
  pause
  exit /b 1
)
python app.py
pause
