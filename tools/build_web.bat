@echo off
REM ============================================================
REM  Сборка веб-версии для размещения онлайн (статика Flutter Web)
REM  Результат: build\web\ — залейте на любой хостинг
REM ============================================================
cd /d "%~dp0.."

python -m pip install -r requirements.txt
if errorlevel 1 goto :err
python -m normai.cli init

flet build web app/main.py --yes --no-cdn
if errorlevel 1 goto :err

echo.
echo Готово! Веб-версия: build\web\
pause
exit /b 0

:err
echo ОШИБКА СБОРКИ
pause
exit /b 1
