@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
if exist "%~dp0.venv\Scripts\python.exe" set "PATH=%~dp0.venv\Scripts;%PATH%"
set "PYTHONUTF8=1"
if not exist "%~dp0ParallelFirst.exe" (
    echo Build the launcher first. Run python -B build.py from the FrameShuttle folder. 1>&2
    if not defined FIRSTRENDER_NO_PAUSE pause
    exit /b 1
)
if "%~1"=="" goto pick
if not "%~2"=="" goto help
if /i not "%~x1"==".blend" goto help
echo 正在按保存的 CPU 或 GPU 选择运行。普通 GPU 工程使用 OptiX。看到 FIRST_READY 并正常退出后再交付。
"%~dp0ParallelFirst.exe" "%~f1" --source-device
goto finished
:pick
python -B -u "%~dp0ParallelChoose.py" --source-device
goto finished
:help
echo 请拖入一个可信的本地 .blend 文件。 1>&2
if not defined FIRSTRENDER_NO_PAUSE pause
exit /b 2
:finished
set "result=%errorlevel%"
if not "%result%"=="0" if not defined FIRSTRENDER_NO_PAUSE pause
exit /b %result%
