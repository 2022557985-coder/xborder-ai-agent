@echo off
chcp 65001 >nul
cd /d %~dp0
echo [1/2] 初始化数据库（已存在则跳过）...
python scripts\init_db.py
echo [2/2] 启动 API 服务 http://127.0.0.1:8000/docs
python -m uvicorn app.api.main:app --host 127.0.0.1 --port 8000
pause
