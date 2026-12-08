@echo off
REM ============================================================
REM  Сборка EXE (Windows)
REM  Требования: Python 3.10+, доступ к PyPI
REM  Результат:  build\windows\...  (папка приложения ИИ инженер)
REM ============================================================
cd /d "%~dp0.."

python -m pip install -r requirements.txt
if errorlevel 1 goto :err

python -m normai.cli init

flet build windows app/main.py --yes
if errorlevel 1 goto :err

echo.
echo Готово! Ищите приложение в каталоге build\windows\
echo Перед запуском положите корпус: data\corpus\... (см. README)
pause
exit /b 0

:err
echo ОШИБКА СБОРКИ — см. сообщения выше
pause
exit /b 1
