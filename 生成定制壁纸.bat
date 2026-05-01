@echo off
cd /d "%~dp0"

REM ============================================================
REM 定制能量壁纸 - 单单生成 - 双击运行
REM
REM 使用步骤：
REM   1. 打开 定制订单.yaml，填好客户姓名/性别/阴历八字/所选功效（1-3 项）
REM   2. 双击本 bat
REM   3. 输出在 ..\..\产品物料\CustomOrders\<姓名>-<时间戳>\
REM      - wallpaper.png   壁纸成图
REM      - 设计说明.md     给客户看的解释文档
REM      - prompt.md       本单 prompt 存档
REM
REM 配置来源：
REM   Python 环境 : ..\壁纸样机生成器\.env 的 PYTHON_EXE
REM   API 凭证    : 当前目录 .env 的 OPENAI_BASE_URL + OPENAI_API_KEY
REM
REM 改本文件请走：
REM   python 工具\build_bat.py
REM ============================================================

set "ENV_PYTHON=..\壁纸样机生成器\.env"
set "PYTHON_EXE="
for /f "tokens=1,* delims==" %%a in ('findstr /b /c:"PYTHON_EXE=" "%ENV_PYTHON%"') do set "PYTHON_EXE=%%b"

if not defined PYTHON_EXE (
    echo [错误] 在 %ENV_PYTHON% 中没找到 PYTHON_EXE 配置
    echo 请在 %ENV_PYTHON% 里加一行：PYTHON_EXE=C:\path\to\python.exe
    pause
    exit /b 1
)

if not exist "%PYTHON_EXE%" (
    echo [错误] Python 不存在：%PYTHON_EXE%
    pause
    exit /b 1
)

if not exist ".env" (
    echo [错误] 当前目录缺少 .env 文件
    echo 请先把 .env.example 复制为 .env 并填写 API 凭证
    pause
    exit /b 1
)

if not exist "定制订单.yaml" (
    echo [错误] 当前目录缺少 定制订单.yaml
    echo 请先填好客户信息再双击
    pause
    exit /b 1
)

set "SCRIPT=generate_custom.py"

echo ====================================
echo   Custom Wallpaper Generator
echo ====================================
echo Python : %PYTHON_EXE%
echo Script : %SCRIPT%
echo Order  : 定制订单.yaml
echo.

chcp 65001 >nul

"%PYTHON_EXE%" "%SCRIPT%"
set "EXITCODE=%ERRORLEVEL%"

echo.
echo ====================================
echo  Finished. Exit code: %EXITCODE%
echo  Press any key to close window.
echo ====================================
pause >nul
exit /b %EXITCODE%
