"""CLI NormAI: импорт корпуса, поиск, проверка статусов, RAG-вопросы.

Примеры:
    python -m normai.cli init
    python -m normai.cli import-md data/corpus/norm-md-db/data
    python -m normai.cli search "глубина заложения фундамента"
    python -m normai.cli status "СП 22.13330.2016"
    python -m normai.cli ask "какое минимальное расстояние от ЛЭП до здания?"
"""

from __future__ import annotations

import argparse
import json
import sys

from . import config


def _connect():
    from .db import connect

    config.ensure_dirs()
    return connect()


def cmd_init(_args) -> int:
    conn = _connect()
    from .db import stats

    print("База создана:", config.DB_PATH)
    print("Статистика:", stats(conn))
    return 0


def cmd_import_md(args) -> int:
    from .ingest.markdown_doc import import_markdown_file, import_markdown_tree
    from pathlib import Path

    conn = _connect()
    root = Path(args.path)
    if root.is_file():
        print(import_markdown_file(conn, root))
        return 0
    results = import_markdown_tree(conn, root)
    ok = [r for r in results if "error" not in r]
    bad = [r for r in results if "error" in r]
    print(f"Импортировано документов: {len(ok)}, пунктов: {sum(r['clauses'] for r in ok)}")
    for r in bad:
        print(f"  ОШИБКА {r.get('file')}: {r['error']}")
    from .db import stats

    print("Итого в базе:", stats(conn))
    return 0


def cmd_import_text(args) -> int:
    from pathlib import Path

    from .db import insert_clauses, upsert_document
    from .ingest.plain import split_clauses
    from .search.tokenizer import detect_kind, normalize_code

    conn = _connect()
    path = Path(args.path)
    text = path.read_text(args.encoding)
    code = args.code or path.stem
    doc = {
        "code": code,
        "code_key": normalize_code(code),
        "title": args.title or code,
        "kind": detect_kind(code),
        "status": "unknown",
        "source": "local",
        "source_url": None,
    }
    doc_id = upsert_document(conn, doc)
    n = insert_clauses(conn, doc_id, code, split_clauses(text))
    conn.commit()
    print(f"Импортировано: {code} — {n} пунктов")
    return 0


def cmd_import_meganorm(args) -> int:
    from .ingest.meganorm import import_catalog

    conn = _connect()

    def progress(msg: str) -> None:
        print(msg, flush=True)

    results = import_catalog(
        conn, catalog=args.catalog, limit=args.limit, pages=args.pages, progress=progress
    )
    ok = [r for r in results if "error" not in r]
    print(f"Готово: {len(ok)} документов")
    for r in results:
        if "error" in r:
            print(f"  ОШИБКА {r['url']}: {r['error']}")
    return 0


def cmd_import_cntd(args) -> int:
    from .ingest.cntd import import_document_url

    conn = _connect()
    print(import_document_url(conn, args.url))
    return 0


def cmd_import_fcs(args) -> int:
    from .ingest.fcs import register_found

    conn = _connect()
    items = register_found(conn, args.query)
    for it in items:
        print(f"  {it['code']} — {it.get('title') or ''}")
    print(f"Найдено и зарегистрировано: {len(items)}")
    return 0


def cmd_search(args) -> int:
    from .rag import search_only
    from .search.tokenizer import make_snippet

    conn = _connect()
    hits = search_only(conn, args.query, limit=args.limit)
    if args.json:
        print(
            json.dumps(
                [
                    {
                        "code": h.doc_code,
                        "title": h.doc_title,
                        "status": h.doc_status,
                        "path": h.path,
                        "heading": h.heading,
                        "text": h.text,
                        "score": h.score,
                    }
                    for h in hits
                ],
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if not hits:
        print("Ничего не найдено. Импортируйте корпус: import-md / import-meganorm")
        return 1
    for i, h in enumerate(hits, 1):
        snippet, _ = make_snippet(h.text, args.query)
        status = {"active": "[действует]", "cancelled": "[ОТМЕНЁН]"}.get(
            h.doc_status, "[статус неизвестен]"
        )
        print(f"{i}. {h.doc_code} {status} — п. {h.path}")
        print(f"   {h.doc_title}")
        if h.heading:
            print(f"   Раздел: {h.heading}")
        print(f"   {snippet}")
        print()
    return 0


def cmd_status(args) -> int:
    from .status import check_status

    result = check_status(args.code)
    if not result["results"]:
        print(f"Не найдено в реестрах. {result.get('error') or ''}")
        return 1
    for r in result["results"]:
        mark = {"active": "действует", "cancelled": "ОТМЕНЁН"}.get(
            r["status"], r["status"]
        )
        print(f"{r['code']} — {mark} ({r['source']})")
        print(f"  {r['title']}")
        print(f"  {r['url']}")
    print(f"Проверено: {result['checked_at']}")
    return 0


def cmd_ask(args) -> int:
    from .rag import ask

    conn = _connect()
    result = ask(conn, args.query, limit=args.limit, use_llm=not args.no_llm)
    print(f"Режим: {result.mode}")
    if result.error:
        print(f"LLM: {result.error}")
    if result.answer:
        print("\n" + result.answer)
    print("\nИсточники:")
    for h in result.hits:
        print(f"  — {h.doc_code}, п. {h.path}: {h.doc_title}")
    return 0


def cmd_packs(_args) -> int:
    from .packs import list_packs

    for p in list_packs():
        print(f"{p['name']:12} {p['title']} — {p['docs']} док.")
        print(f"             {p['description']}")
    return 0


def cmd_pack_import(args) -> int:
    from pathlib import Path

    from .packs import get_pack, register_pack_docs
    from .search.tokenizer import detect_kind, normalize_code

    conn = _connect()
    pack = get_pack(args.name)
    if not pack:
        print(f"Неизвестный пакет: {args.name}")
        return 1

    # 1) реестр документов пакета (без текстов — только метаданные и ссылки)
    reg = register_pack_docs(conn, args.name)
    print(f"Пакет «{pack['title']}»: документов в реестре +{reg['added']} (всего {reg['total']})")

    # 2) локальный корпус corpus/<name>/ если есть
    corpus_dir = config.ROOT / "corpus" / args.name
    imported = []
    if corpus_dir.is_dir():
        from .ingest.markdown_doc import import_markdown_file

        for md in sorted(corpus_dir.glob("*.md")):
            try:
                imported.append(import_markdown_file(conn, md, source=f"pack:{args.name}"))
            except Exception as exc:  # noqa: BLE001
                print(f"  ОШИБКА {md.name}: {exc}")
    else:
        print(f"Каталог {corpus_dir} не найден — только реестр документов")
    if imported:
        print(f"Импортировано локальных документов: {len(imported)}, "
              f"пунктов: {sum(r['clauses'] for r in imported)}")

    if args.fill:
        filled = 0
        for d in pack["docs"]:
            url = d.get("url") or ""
            row = conn.execute(
                "SELECT id FROM documents WHERE code = ?", (d["code"],)
            ).fetchone()
            if row:
                have = conn.execute(
                    "SELECT count(*) FROM clauses WHERE doc_id = ?", (row["id"],)
                ).fetchone()[0]
                if have:
                    continue
            try:
                if "meganorm.ru" in url:
                    from .ingest.meganorm import import_document_url as import_url
                elif "docs.cntd.ru" in url:
                    from .ingest.cntd import import_document_url as import_url
                else:
                    continue
                res = import_url(conn, url)
                print(f"  Загружено: {res['code']} — {res['clauses']} пунктов")
                filled += 1
            except Exception as exc:  # noqa: BLE001 — один документ не рвёт пакет
                print(f"  ОШИБКА {d['code']} ({url}): {exc}")
        print(f"Дозагружено документов: {filled}")

    from .db import stats

    print("Итого в базе:", stats(conn))
    return 0


def cmd_update(args) -> int:
    from .updater import check_app_version, update_data

    conn = _connect()
    if args.check_only:
        v = check_app_version()
        if v["error"]:
            print(f"Проверка не удалась: {v['error']}")
            return 1
        if v["update_available"]:
            print(f"Доступна новая версия {v['latest']} (установлена {v['current']})")
            print(f"  {v['url']}")
        else:
            print(f"Версия актуальна ({v['current']})")
        return 0

    def progress(msg: str) -> None:
        print(msg, flush=True)

    report = update_data(conn, progress=progress)
    v = report["version"]
    if v["update_available"]:
        print(f"\n★ Доступна новая версия {v['latest']}: {v['url']}")
    print("Готово.")
    return 0


def cmd_version(_args) -> int:
    from . import __version__
    from .updater import check_app_version

    print(f"ИИ инженер {__version__}")
    v = check_app_version()
    if v["error"]:
        print(f"(проверка версии: {v['error']})")
    elif v["update_available"]:
        print(f"Доступна новая версия {v['latest']}: {v['url']}")
    else:
        print("Версия последняя.")
    return 0


def cmd_stats(_args) -> int:
    from .db import stats

    print(json.dumps(stats(_connect()), ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="normai", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="создать базу").set_defaults(func=cmd_init)
    sub.add_parser("stats", help="статистика базы").set_defaults(func=cmd_stats)

    sp = sub.add_parser("import-md", help="импорт markdown-корпуса (norm-md-db)")
    sp.add_argument("path", help="файл .md или каталог")
    sp.set_defaults(func=cmd_import_md)

    sp = sub.add_parser("import-text", help="импорт обычного текста/HTML-файла")
    sp.add_argument("path")
    sp.add_argument("--code", help="обозначение, напр. 'СП 16.13330.2017'")
    sp.add_argument("--title", default=None)
    sp.add_argument("--encoding", default="utf-8")
    sp.set_defaults(func=cmd_import_text)

    sp = sub.add_parser("import-meganorm", help="загрузка документов с megаnorm.ru")
    sp.add_argument("--catalog", choices=["sp", "gost", "snip"], default="sp")
    sp.add_argument("--limit", type=int, default=20)
    sp.add_argument("--pages", type=int, default=1)
    sp.set_defaults(func=cmd_import_meganorm)

    sp = sub.add_parser("import-cntd", help="загрузка документа docs.cntd.ru по URL")
    sp.add_argument("url")
    sp.set_defaults(func=cmd_import_cntd)

    sp = sub.add_parser("import-fcs", help="поиск СП в реестре ФАУ «ФЦС»")
    sp.add_argument("query", help="номер СП, напр. '22.13330'")
    sp.set_defaults(func=cmd_import_fcs)

    sp = sub.add_parser("search", help="поиск по корпусу")
    sp.add_argument("query")
    sp.add_argument("--limit", type=int, default=10)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_search)

    sp = sub.add_parser("status", help="онлайн-проверка статуса документа")
    sp.add_argument("code", help="например 'СП 22.13330.2016'")
    sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("ask", help="RAG-вопрос (поиск + опционально LLM)")
    sp.add_argument("query")
    sp.add_argument("--limit", type=int, default=8)
    sp.add_argument("--no-llm", action="store_true")
    sp.set_defaults(func=cmd_ask)

    sub.add_parser("packs", help="список тематических пакетов").set_defaults(
        func=cmd_packs
    )

    sp = sub.add_parser("pack-import", help="импорт тематического пакета")
    sp.add_argument("name", help="tepl_seti | energo | pozh | stroit")
    sp.add_argument(
        "--fill",
        action="store_true",
        help="дозагрузить тексты документов пакета с meganorm.ru и docs.cntd.ru",
    )
    sp.set_defaults(func=cmd_pack_import)

    sp = sub.add_parser("update", help="Автообновление: версия + статусы документов")
    sp.add_argument("--check-only", action="store_true", help="только проверить версию")
    sp.set_defaults(func=cmd_update)

    sub.add_parser("version", help="версия и проверка обновления").set_defaults(
        func=cmd_version
    )

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
