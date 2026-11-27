@echo off
REM =====================================================================
REM  Chạy pipeline kho NVL – bấm đúp file này sau khi bỏ file Excel vào data\inbox
REM  Đặt file ở thư mục gốc dự án nvl-pipeline (cùng chỗ với .venv, data, src).
REM =====================================================================
setlocal
chcp 65001 >nul
set PYTHONUTF8=1

REM Thư mục gốc dự án = thư mục chứa file .bat này
cd /d "%~dp0"

REM Lệnh pipeline: đổi nếu CLI của bạn dùng tên lệnh khác (vd: load, build, month)
set "PIPELINE_CMD=run"

if not exist ".venv\Scripts\python.exe" (
    echo [LỖI] Không tìm thấy môi trường .venv. Hãy cài đặt dự án trước.
    goto :end
)

dir /b "data\inbox\*.xls*" 2>nul | findstr /v /b "~$" >nul
if errorlevel 1 (
    echo Không có file Excel mới trong data\inbox. Không có gì để chạy.
    goto :end
)

echo Đang chạy pipeline... (log chi tiết: logs\nvl_pipeline.log)
echo.
".venv\Scripts\python.exe" -m nvl_pipeline %PIPELINE_CMD%
set "RC=%ERRORLEVEL%"

echo.
if "%RC%"=="0" (
    echo ===== HOÀN TẤT =====
) else (
    echo ===== CÓ LỖI ^(mã %RC%^) =====
    echo Xem logs\nvl_pipeline.log và data\failed\*.error.txt
)

:end
echo.
pause
endlocal
