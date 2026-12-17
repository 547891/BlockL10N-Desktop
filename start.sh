#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
if ! command -v python3 >/dev/null 2>&1; then
  echo "未找到 python3，请先安装 Python 3.10 或更高版本。"
  exit 1
fi
python3 -m pip install -r requirements.txt --quiet
exec python3 app.py
