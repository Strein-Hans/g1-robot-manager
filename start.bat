@echo off
chcp 65001 >nul
title G1 D435i 相机管理工具
cd /d %~dp0

echo.
echo ============================================
echo   G1 机器人 D435i 相机管理工具
echo ============================================
echo.
echo 正在安装依赖...
pip install -q flask paramiko requests
echo.
echo 启动服务...
python app.py
pause
