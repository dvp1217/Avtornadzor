@echo off
REM ============================================================
REM  Сборка APK (Windows)
REM  Требования: Python 3.10+, JDK 17, Android SDK
REM  (Flet сам установит JDK/SDK при первой сборке)
REM  Результат:  build\apk\app-release.apk
REM ============================================================
cd /d "%~dp0.."

python -m pip install -r requirements.txt
if errorlevel 1 goto :err

flet build apk app/main.py --yes --split-per-abi
if errorlevel 1 goto :err

echo.
echo Готово! APK: build\apk\
pause
exit /b 0

:err
echo ОШИБКА СБОРКИ — см. сообщения выше
pause
exit /b 1
