"""Сборка ПОЛНОЙ базы normai.db для релиза.

Порядок:
  1) база-основа скачивается из предыдущего релиза (asset normai.db) —
     реестр 40+ документов и все проверенные статусы;
  2) импорт локального корпуса пакета (corpus/<pack>/*.md);
  3) ПРИНУДИТЕЛЬНЫЙ импорт полных текстов приоритетных документов с
     meganorm.ru / docs.cntd.ru: пункты документа удаляются и заменяются
     полным текстом (это добавляет приложения А, Б, В, Г, Д с таблицами —
     в корпусе только ключевые разделы);
  4) проверка: количество пунктов, наличие пунктов-приложений у СП 124.

Сеть есть только в CI: локально скрипт можно запускать с --no-fetch
(шаги 1 и 3 пропускаются — работает импорт корпуса).

Запуск:
    python tools/build_full_db.py --data-dir data --pack tepl_seti
    python tools/build_full_db.py --data-dir data --pack tepl_seti \
        --base-url <URL asset normai.db>
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Приоритетные документы: полный текст ЗАМЕНЯЕТ ключевые разделы корпуса.
# URL берутся из реестра пакета (normai/packs.py).
FORCE_FULL_IMPORT_TEPL = [
    "СП 124.13330.2012",   # приложения А, Б, В, Г, Д с таблицами расстояний
    "СНиП 41-02-2003",     # приложение Б* (отменён, но его цитируют в экспертизе)
    "СП 61.13330.2012",    # тепловая изоляция
    "СП 60.13330.2016",    # отопление, вентиляция
    "СП 73.13330.2016",    # внутренние санитарно-технические системы
    "СП 265.1325800.2016", # коллекторы коммуникационные
    "ГОСТ 30732-2020",     # ППУ-трубопроводы
]


def _log(msg: str) -> None:
    print(msg, flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=str(ROOT / "data"))
    ap.add_argument("--pack", default="tepl_seti")
    ap.add_argument("--base-url", default=os.environ.get("BASE_DB_URL", ""))
    ap.add_argument(
        "--no-fetch",
        action="store_true",
        help="без сети: без скачивания базы-основы и без полных текстов",
    )
    ap.add_argument("--out", default="normai.db", help="имя итогового файла в data-dir")
    args = ap.parse_args()

    data_dir = Path(args.data_dir).resolve()
    os.environ["NORMAI_DATA"] = str(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    db_path = data_dir / args.out
    if db_path.exists() and args.base_url:
        # перекачиваем базу-основу заново (существующий файл не нужен)
        db_path.unlink()

    # --- 1) база-основа из предыдущего релиза -----------------------------
    if not args.no_fetch:
        if args.base_url:
            _log(f"Скачиваю базу-основу: {args.base_url}")
            import httpx

            with httpx.Client(timeout=300, follow_redirects=True) as cl:
                with cl.stream("GET", args.base_url) as resp:
                    resp.raise_for_status()
                    tmp = db_path.with_suffix(".part")
                    with tmp.open("wb") as f:
                        for chunk in resp.iter_bytes():
                            f.write(chunk)
            tmp.replace(db_path)
        else:
            _log("--base-url не задан: начинаю с пустой базы (init + корпус)")

    from normai.db import connect, stats

    # connect() сам создаёт схему, если файла ещё нет
    conn = connect(db_path)

    # --- 2) реестр + локальный корпус пакета ------------------------------
    from normai.packs import get_pack, register_pack_docs

    pack = get_pack(args.pack)
    if not pack:
        _log(f"Неизвестный пакет: {args.pack}")
        return 1
    reg = register_pack_docs(conn, args.pack)
    _log(f"Реестр пакета «{pack['title']}»: +{reg['added']} (всего {reg['total']})")

    from normai.ingest.markdown_doc import import_markdown_file

    corpus_dir = ROOT / "corpus" / args.pack
    if corpus_dir.is_dir():
        for md in sorted(corpus_dir.glob("*.md")):
            try:
                r = import_markdown_file(conn, md, source=f"pack:{args.pack}")
                _log(f"Корпус: {md.name} — {r['clauses']} пунктов")
            except Exception as exc:  # noqa: BLE001
                _log(f"ОШИБКА корпуса {md.name}: {exc}")

    # --- 3) полные тексты приоритетных документов -------------------------
    if not args.no_fetch:
        from normai.ingest.cntd import import_document_url as import_cntd
        from normai.ingest.meganorm import import_document_url as import_meganorm

        # ВАЖНО: корпусные пункты НЕ удаляем — они гарантируют приложения
        # (разметка полных текстов может дать приложения в другом виде).
        # Полные тексты добавляют недостающие разделы/приложения поверх;
        # дубликаты путей чистятся после всех импортов.
        force = FORCE_FULL_IMPORT_TEPL if args.pack == "tepl_seti" else []
        for code in force:
            meta = next(
                (d for d in pack["docs"] if d.get("code") == code), None
            )
            if not meta or not meta.get("url"):
                _log(f"Полный текст: {code} — нет URL в реестре, пропускаю")
                continue
            try:
                url = meta["url"]
                imp = import_cntd if "docs.cntd.ru" in url else import_meganorm
                res = imp(conn, url)
                _log(f"Полный текст: {code} — {res['clauses']} пунктов")
            except Exception as exc:  # noqa: BLE001 — один документ не рвёт сборку
                conn.rollback()
                _log(f"ОШИБКА полного текста {code}: {exc}")

        # дедупликация: один пункт на (документ, путь) — приоритет у
        # первого вхождения (корпусных пунктов); лишние строки и их FTS
        conn.commit()
        conn.execute(
            "DELETE FROM clauses WHERE id NOT IN "
            "(SELECT MIN(id) FROM clauses GROUP BY doc_id, path)"
        )
        conn.execute(
            "DELETE FROM clauses_fts WHERE clause_id NOT IN (SELECT id FROM clauses)"
        )
        conn.commit()

    # --- 4) проверка -------------------------------------------------------
    from normai.search.tokenizer import detect_kind  # noqa: F401 (прогрев)

    conn.commit()
    st = stats(conn)
    docs, clauses = st.get("documents", 0), st.get("clauses", 0)
    appendices = conn.execute(
        "SELECT COUNT(*) FROM clauses WHERE path LIKE 'А.%' OR path LIKE 'Б.%' "
        "OR path LIKE 'В.%' OR path LIKE 'Г.%' OR path LIKE 'Д.%' "
        "OR lower(substr(text,1,8)) LIKE 'таблица%'"
    ).fetchone()[0]
    sp124_appendix = conn.execute(
        "SELECT COUNT(*) FROM clauses c JOIN documents d ON d.id = c.doc_id "
        "WHERE d.code LIKE '%124.13330%' AND (c.path LIKE 'А.%' OR c.path LIKE 'Б.%' "
        "OR lower(substr(c.text,1,8)) LIKE 'таблица%')"
    ).fetchone()[0]
    summary = {
        "db": str(db_path),
        "documents": docs,
        "clauses": clauses,
        "appendix_clauses": appendices,
        "sp124_appendices": sp124_appendix,
        "size_mb": round(db_path.stat().st_size / (1024 * 1024), 1),
    }
    print("SUMMARY " + json.dumps(summary, ensure_ascii=False), flush=True)

    # жёсткие требования: приложения СП 124 обязаны быть в базе
    if sp124_appendix == 0 and not args.no_fetch:
        _log("ПРОВАЛ: в базе нет приложений СП 124 — проверь импорт")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
