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
    python tools/build_full_db.py --data-dir data --pack tepl_seti,energo
    python tools/build_full_db.py --data-dir data --pack tepl_seti,energo \
        --base-url <URL asset normai.db>
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Приоритетные документы: полный текст ЗАМЕНЯЕТ ключевые разделы корпуса.
# URL берутся из реестра пакета (normai/packs.py). С v1.6 сборка релиза
# идёт по НЕСКОЛЬКИМ пакетам: без energo-документов у ПУЭ 7 и СП 76 в базе
# оставались только реестровые записи без текстов, и ИИ отвечал
# «нет данных» на вопросы про кабели, заземление и электроустановки.
FORCE_FULL_IMPORT = {
    "tepl_seti": [
        "СП 124.13330.2012",   # приложения А, Б, В, Г, Д с таблицами расстояний
        "СНиП 41-02-2003",     # приложение Б* (отменён, но его цитируют в экспертизе)
        "СП 61.13330.2012",    # тепловая изоляция
        "СП 60.13330.2016",    # отопление, вентиляция
        "СП 73.13330.2016",    # внутренние санитарно-технические системы
        "СП 265.1325800.2016", # коллекторы коммуникационные
        "ГОСТ 30732-2020",     # ППУ-трубопроводы
    ],
    "energo": [
        "ПУЭ 7",                        # Правила устройства электроустановок, 7-е изд.
        "ПУЭ 6",                        # Правила устройства электроустановок, 6-е изд. (гл. 2.5 и др.)
        "СП 76.13330.2016",             # электроустановки зданий и помещений
        "СП 256.1325800.2016",          # электроустановки жилых/общественных зданий
        "СП 423.1325800.2018",          # заземление и защита от молнии
        "ГОСТ Р 50571.5.54-2013",       # заземляющие устройства
        "СП 52.13330.2016",             # естественное и искусственное освещение
        "СП 89.13330.2016",             # котельные
        "СП 62.13330.2011",             # газораспределительные системы
        "ГОСТ 12.1.030-81",             # защитное заземление, зануление
        "ГОСТ 14254-2015",              # степени защиты IP
        "РД 34.21.122-87",              # молниезащита
    ],
}

# Объём полных текстов, ниже которого сборка кричит в лог (не роняет CI,
# но релиз надо проверять глазами): у ПУЭ больше 2000 пунктов (оба
# издания) — если импортировалось слишком мало, страница-источник,
# скорее всего, изменилась или отдала заглушку.
MIN_CLAUSES_WARNING = {
    "ПУЭ 7": 300,
    "ПУЭ 6": 500,
    "СП 76.13330.2016": 150,
}

# Запасные источники полного текста: основной URL из реестра может
# отдать заглушку (у ПУЭ «справочная информация» без текста) или
# таймаутить (docs.cntd.ru). Кандидаты импортируются ВСЕ (вставка
# add-only, дубликаты чистятся по (doc_id, path)).
EXTRA_FULLTEXT_URLS = {
    "ПУЭ 7": [
        "https://meganorm.ru/Index2/1/4294849/4294849522.htm",
    ],
    "ПУЭ 6": [
        "https://meganorm.ru/Index2/1/4294814/4294814088.htm",
    ],
    "СП 61.13330.2012": [
        "https://meganorm.ru/mega_doc/norm/perechen/0/sp_61_13330_2012_svod_pravil_teplovaya_izolyatsiya.html",
    ],
    "ГОСТ 30732-2020": [
        "https://meganorm.ru/Data2/1/4293719/4293719478.htm",
    ],
}


def _log(msg: str) -> None:
    print(msg, flush=True)


def _import_full_text_keep_existing(conn, url: str, fallback_code: str) -> dict:
    """Импорт полного текста БЕЗ удаления существующих пунктов документа.

    ВАЖНО: upsert_document при повторном импорте СТИРАЕТ все пункты
    документа (_drop_clauses) — это убивало корпусные приложения А.1/А.3.
    Здесь разбор страницы выполняется вручную (как в meganorm/cntd), а
    вставка — только добавление: недостающие разделы и приложения
    добавляются, существующие пункты остаются (дубликаты чистим позже).
    """
    from normai.ingest import fetch as norm_fetch
    from normai.ingest.html_doc import (
        designation_from_title,
        soup_text,
        title_from_html,
    )
    from normai.ingest.plain import split_clauses
    from normai.db import insert_clauses, upsert_document
    from normai.search.tokenizer import detect_kind, normalize_code

    try:  # meganorm умеет выделять обозначение из «шумных» заголовков
        from normai.ingest.meganorm import _code_from_title
    except ImportError:  # pragma: no cover
        _code_from_title = None

    resp = None
    last_exc: Exception | None = None
    for attempt in (1, 2, 3):  # meganorm/cntd душат частые запросы — ретраи обязательны
        try:
            resp = norm_fetch.get(url, timeout=60.0)
            resp.raise_for_status()
            break
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            resp = None
            if attempt < 3:
                time.sleep(5 * attempt)
    if resp is None:
        raise last_exc if last_exc else RuntimeError(f"fetch failed: {url}")
    html = resp.text
    title = title_from_html(html)
    code = designation_from_title(title)
    if not code and _code_from_title is not None:
        code = _code_from_title(title)
    if not code:
        import re as _re

        m = _re.search(r"([А-ЯЁ][а-яё]+\s+[\d./]+[-–]\d{2,4})", title or "")
        code = m.group(1) if m else fallback_code

    # Приоритет реестра: привязываем пункты к документу реестра (у ПУЭ
    # заголовок meganorm вообще не содержит «ПУЭ 7», у cntd — свои
    # вариации). Если документа ещё нет, он будет создан с кодом реестра.
    if fallback_code:
        code = fallback_code

    clauses = split_clauses(soup_text(html))
    row = conn.execute(
        "SELECT id FROM documents WHERE code = ?", (code,)
    ).fetchone()
    if row:
        doc_id = row["id"]  # существующий документ — пункты НЕ трогаем
    else:
        doc_id = upsert_document(
            conn,
            {  # новый документ — upsert не удаляет (existing is None)
                "code": code,
                "code_key": normalize_code(code),
                "title": title or code,
                "kind": detect_kind(code),
                "status": "unknown",
                "source": "full-text-ci",
                "source_url": url,
            },
        )
    n = insert_clauses(conn, doc_id, code, clauses)
    conn.commit()
    return {"code": code, "clauses": n, "doc_id": doc_id, "url": url}


def _emit_diagnostic_annotations(summary: dict, gate: str, ok: bool = False) -> None:
    """Диагностику — в annotations чек-рана (читаются через api.github.com).

    Логи Actions и артефакты из песочницы недоступны (EOF), а summary
    шага через API не отдаётся. Строки ::notice:: / ::error:: GitHub
    превращает в аннотации check-run — их видно всегда.
    """
    print(
        "::notice::FULLTEXT "
        + json.dumps(summary.get("fulltext", {}), ensure_ascii=False),
        flush=True,
    )
    errs = summary.get("fulltext_errors", {})
    if errs:
        print(
            "::error::FULLTEXT_ERRORS "
            + json.dumps(errs, ensure_ascii=False)[:1200],
            flush=True,
        )
    level = "notice" if ok else "error"
    print(f"::{level}::GATE {gate}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=str(ROOT / "data"))
    ap.add_argument("--pack", default="tepl_seti,energo")
    ap.add_argument("--base-url", default=os.environ.get("BASE_DB_URL", ""))
    ap.add_argument(
        "--no-fetch",
        action="store_true",
        help="без сети: без скачивания базы-основы и без полных текстов",
    )
    ap.add_argument("--out", default="normai.db", help="имя итогового файла в data-dir")
    args = ap.parse_args()

    pack_names = [p.strip() for p in args.pack.split(",") if p.strip()]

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

    # --- 2) реестр + локальный корпус каждого пакета ----------------------
    from normai.packs import get_pack, register_pack_docs

    packs = {}
    for pack_name in pack_names:
        pack = get_pack(pack_name)
        if not pack:
            _log(f"Неизвестный пакет: {pack_name}")
            return 1
        packs[pack_name] = pack
        reg = register_pack_docs(conn, pack_name)
        _log(f"Реестр пакета «{pack['title']}»: +{reg['added']} (всего {reg['total']})")

        from normai.ingest.markdown_doc import import_markdown_file

        corpus_dir = ROOT / "corpus" / pack_name
        if corpus_dir.is_dir():
            for md in sorted(corpus_dir.glob("*.md")):
                try:
                    r = import_markdown_file(conn, md, source=f"pack:{pack_name}")
                    _log(f"Корпус: {md.name} — {r['clauses']} пунктов")
                except Exception as exc:  # noqa: BLE001
                    _log(f"ОШИБКА корпуса {md.name}: {exc}")

    # --- 3) полные тексты приоритетных документов -------------------------
    fulltext_counts: dict[str, int] = {}
    fulltext_errors: dict[str, str] = {}
    if not args.no_fetch:
        # ВАЖНО: импорт БЕЗ удаления существующих пунктов — корпусные
        # приложения А.1/А.3 обязаны выжить, полный текст только добавляет
        # разделы и приложения (дубликаты путей чистятся ниже).
        for pack_name, pack in packs.items():
            force = FORCE_FULL_IMPORT.get(pack_name, [])
            for code in force:
                meta = next(
                    (d for d in pack["docs"] if d.get("code") == code), None
                )
                if not meta or not meta.get("url"):
                    _log(f"Полный текст: {code} — нет URL в реестре, пропускаю")
                    continue
                try:
                    res = _import_full_text_keep_existing(conn, meta["url"], code)
                    fulltext_counts[code] = res["clauses"]
                    _log(
                        f"Полный текст: {code} — +{res['clauses']} пунктов "
                        f"(как «{res['code']}»)"
                    )
                    low = MIN_CLAUSES_WARNING.get(code)
                    if low and res["clauses"] < low:
                        _log(
                            f"ВНИМАНИЕ: {code} — всего {res['clauses']} пунктов "
                            f"(ожидалось ≥ {low}); источник мог измениться"
                        )
                except Exception as exc:  # noqa: BLE001 — один документ не рвёт сборку
                    conn.rollback()
                    fulltext_errors[code] = str(exc)[:200]
                    _log(f"ОШИБКА полного текста {code}: {exc}")
                finally:
                    time.sleep(2)  # пауза между документами — бережём источник

                # Запасные источники: основной URL может отдать заглушку
                # (0 пунктов) или таймаутить — пробуем альтернативы всегда.
                for alt_url in EXTRA_FULLTEXT_URLS.get(code, []):
                    try:
                        res = _import_full_text_keep_existing(conn, alt_url, code)
                        fulltext_counts[f"{code} (alt)"] = res["clauses"]
                        _log(
                            f"Полный текст (alt): {code} — +{res['clauses']} "
                            f"пунктов из {alt_url}"
                        )
                    except Exception as exc:  # noqa: BLE001
                        conn.rollback()
                        fulltext_errors[f"{code} (alt)"] = str(exc)[:200]
                        _log(f"ОШИБКА полного текста (alt) {code}: {exc}")
                    finally:
                        time.sleep(2)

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
    pue_clauses = conn.execute(
        "SELECT COUNT(*) FROM clauses c JOIN documents d ON d.id = c.doc_id "
        "WHERE d.code LIKE '%ПУЭ%'"
    ).fetchone()[0]
    summary = {
        "db": str(db_path),
        "documents": docs,
        "clauses": clauses,
        "appendix_clauses": appendices,
        "sp124_appendices": sp124_appendix,
        "pue_clauses": pue_clauses,
        "fulltext": fulltext_counts,
        "fulltext_errors": fulltext_errors,
        "size_mb": round(db_path.stat().st_size / (1024 * 1024), 1),
    }
    print("SUMMARY " + json.dumps(summary, ensure_ascii=False), flush=True)
    if not args.no_fetch:
        _emit_diagnostic_annotations(
            summary,
            "ok pue=" + str(pue_clauses) + " docs=" + str(docs) + " clauses=" + str(clauses),
            ok=True,
        )

    # жёсткие требования: приложения СП 124 и текст ПУЭ обязаны быть в базе
    if sp124_appendix == 0 and not args.no_fetch:
        _log("ПРОВАЛ: в базе нет приложений СП 124 — проверь импорт")
        _emit_diagnostic_annotations(summary, f"sp124_appendices=0 pue={pue_clauses}")
        return 2
    low_pue = MIN_CLAUSES_WARNING.get("ПУЭ 7")
    if not args.no_fetch and low_pue and pue_clauses < low_pue:
        _log(
            f"ПРОВАЛ: у ПУЭ {pue_clauses} пунктов (< {low_pue}) — "
            "релиз без текста ПУЭ выпускать нельзя"
        )
        _emit_diagnostic_annotations(summary, f"pue_clauses={pue_clauses} < {low_pue}")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
