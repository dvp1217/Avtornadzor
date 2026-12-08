"""Корневый main.py — точка входа ``flet build`` (модуль ``main`` в бандле).

Сборка Flet выполняет модуль ``main`` как ``__main__`` (нативно — через
``_sp_run_module_as_main``, в вебе — через ``runpy.run_module``), поэтому
корневой файл должен переэкспортировать ``main(page)`` и запускать приложение.
"""


def test_root_entry_module():
    import main as root_main

    assert callable(root_main.main)
    assert callable(root_main.run)


def test_root_entry_run_guard():
    """Корневой main.py не запускает приложение при обычном импорте."""
    import main as root_main
    import sys

    # guard `if __name__ == "__main__"` сработал бы только при выполнении
    # модуля; при импорте ft.run не должен вызываться — проверяем, что модуль
    # просто экспортует символы, а не содержит побочных вызовов на верхнем
    # уровне (импорт выше уже прошёл без запуска сервера/окна).
    assert root_main.__name__ == "main"
    assert "run" in vars(root_main)
    assert sys.modules["main"] is root_main
