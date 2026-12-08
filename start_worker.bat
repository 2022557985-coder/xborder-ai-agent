@echo off
chcp 65001 >nul
cd /d %~dp0
echo 启动 Celery worker（队列 xborder，solo 池）
echo 需要 Redis 已运行：redis://127.0.0.1:6379/0
python scripts\run_worker.py
pause
