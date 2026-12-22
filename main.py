"""Точка входа Flet (сборка EXE/APK/web).

Flet 1.x собирает приложение из каталога и запускает модуль ``main``
(``flet build <платформа>`` из корня репозитория). Реализация интерфейса —
в ``app/main.py`` (её же использует ``python app/main.py`` и ``flet run``);
здесь только точка входа и запуск.
"""

from app.main import main, run  # noqa: F401  — переэкспортируется для Flet

if __name__ == "__main__":
    run()
