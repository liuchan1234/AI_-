@echo off
chcp 65001 >nul
echo ============================================
echo  量化选股助手 - 启动脚本
echo ============================================
echo.
echo [1/2] 首次运行需准备数据...
cd /d "%~dp0"
python prepare_web_data.py
echo.
echo [2/2] 启动服务...
echo 启动后浏览器访问: http://localhost:5000
echo 按 Ctrl+C 停止服务
echo.
python app.py
pause
