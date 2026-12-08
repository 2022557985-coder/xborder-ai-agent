@echo off
chcp 65001 >nul
cd /d %~dp0
echo 启动中文管理后台 http://localhost:8501
python -m streamlit run streamlit_app.py --server.port 8501
pause
