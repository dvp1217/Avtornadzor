# НормаПад (NormAI) — нормы на площадке

**Локальный ИИ-справочник нормативных допусков и расстояний** для работы на строительной площадке: СП, ГОСТ, СНиП, СанПиН, ПУЭ — поиск по пунктам с цитатами, проверка актуальности по официальным реестрам, опциональный ответ локального ИИ. Полностью офлайн-база, без платных API.

> ⚠️ **Дисклеймер:** приложение носит справочный характер. Перед применением откройте официальную действующую редакцию документа и сверьте пункт. Тексты нормативных документов — официальные документы, не охраняемые авторским правом (ГК РФ ст. 1259 п. 6); цитирование с указанием источника законно.

---

## Статус MVP

| Возможность | Статус |
|---|---|
| Импорт корпуса из norm-md-db (markdown, 8 документов в комплекте) | ✅ |
| Полнотекстовый поиск по пунктам (BM25 + русский стемминг, офлайн) | ✅ |
| Поиск по обозначению («СП 22.13330.2016») | ✅ |
| Онлайн-проверка статуса: protect.gost.ru (ФГИС Росстандарта), api.faufcc.ru (ФАУ «ФЦС») | ✅ |
| RAG-ответы локального LLM с цитатами пунктов (llama.cpp / Ollama / LM Studio) | ✅ (desktop; Android — endpoint) |
| Загрузка корпуса с megаnorm.ru, docs.cntd.ru | ✅ экспериментально |
| Интерфейс Flet (десктоп + веб) | ✅ |
| Сборка EXE / APK | ✅ скриптами |
| Векторный поиск (ONNX-эмбеддинги) | 🔌 опционально (см. ниже) |

## Архитектура

```
источники (бесплатные)                 ядро (Python)                     устройства
─────────────────────                  ─────────────────────────          ──────────
norm-md-db (GitHub, markdown)   ┐
meganorm.ru (HTML)              ├─► нормализация в ПУНКТЫ ─► SQLite ─┬─► BM25 + стемминг (офлайн)
docs.cntd.ru (HTML)             │    (номер, раздел, текст,          │   [+ опц. векторы ONNX]
локальные файлы/PDF              │     документ, статус, редакция)    ├─► Flet UI ─► EXE (Windows)
api.faufcc.ru (JSON, ФЦС)  ─────┤                                     │            APK (Android)
protect.gost.ru (статусы)  ─────┘                                     └─► llama.cpp LLM ─► ответ
                                                                      с цитатой пункта (опц.)
```

**Ключевой принцип:** ИИ переформулирует запрос на язык норматива, но **цифры берутся только из найденного текста пункта** — с указанием документа, номера пункта и статуса. Без LLM приложение работает как умный поиск (это основной режим на площадке).

## Источники данных (бесплатные, без платных API)

| Источник | Что даёт | Как используется |
|---|---|---|
| [norm-md-db](https://github.com/ivan-in-sky/norm-md-db) | Готовые markdown-тексты СП/ГОСТ с пунктами и статусами | `import-md` (в комплекте для старта) |
| [meganorm.ru](https://meganorm.ru) | 300+ тыс. документов по строительству, полные тексты | `import-meganorm` (с проверкой robots.txt и паузами) |
| [docs.cntd.ru](https://docs.cntd.ru) | 138 тыс. НТД («Кодекс»), статусы и редакции | `import-cntd <url>` |
| [api.faufcc.ru](https://faufcc.ru/deiatelnost/normirovanie-i-standartizatsiia/reestr-svodov-pravil) | Официальный реестр СП ФАУ «ФЦС» + PDF | `import-fcs`, проверка статуса |
| [protect.gost.ru](https://protect.gost.ru) | Федеральный информационный фонд стандартов: статусы ГОСТ/СП | проверка статуса |
| [files.stroyinf.ru](https://files.stroyinf.ru) | Офлайн-архив ~200 тыс. документов (скачивание целиком) | импорт локальных файлов (план) |
| pravo.gov.ru, consultant.ru | ФЗ, ТР, постановления | импорт локальных файлов (план) |

Почему не NormaCS: их API — это COM-интерфейс к **установленной платной лицензии** (от ~11 тыс. ₽/мес + USB-ключ); бесплатная версия даёт только статусы без текстов. Для локального ИИ это не требуется — официальные тексты доступны легально и бесплатно.

## Быстрый старт

```bash
# 1. окружение
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 2. база + корпус (в комплекте 8 документов / ~1700 пунктов)
python -m normai.cli init
python -m normai.cli import-md data/corpus/norm-md-db/data

# 3. поиск
python -m normai.cli search "глубина заложения фундамента"
python -m normai.cli search "расстояние от ЛЭП до жилого здания"
python -m normai.cli ask "какое минимальное расстояние до границы участка?" --no-llm

# 4. проверка статуса онлайн (бесплатно, без ключей)
python -m normai.cli status "СП 22.13330.2016"

# 5. интерфейс
python app/main.py            # десктопное окно
python app/main.py --web      # http://localhost:8550
```

### Наполнение корпуса

```bash
# загрузка документов с megаnorm.ru (SP-каталог, с паузами и robots.txt)
python -m normai.cli import-meganorm --catalog sp --limit 30

# конкретный документ docs.cntd.ru
python -m normai.cli import-cntd https://docs.cntd.ru/document/1200088314

# свой текстовый файл (пункты разбиваются по нумерации «5.1.1 …»)
python -m normai.cli import-text myfile.txt --code "СП 16.13330.2017"

# СП из официального реестра ФЦС (метаданные + ссылка на PDF)
python -m normai.cli import-fcs 22.13330
```

### Локальный LLM (опционально)

Десктоп (Windows/Linux/macOS) — любой OpenAI-совместимый сервер:

```bash
# вариант A: llama.cpp
llama-server -m data/models/qwen2.5-7b-instruct-q4_k_m.gguf --host 127.0.0.1 --port 8080
# вариант B: Ollama
ollama serve   # endpoint: http://127.0.0.1:11434/v1
```

Затем в приложении: Настройки → endpoint `http://127.0.0.1:8080/v1`, модель, тумблер «ИИ-ответ». Рекомендуемые модели (2–5 ГБ): **Qwen2.5-7B-Instruct Q4_K_M**, **Qwen2.5-3B**, **RuadaptLLM-3B** — хорошо работают с русским.

**Android (APK):** в MVP LLM подключается по endpoint — запустите llama-server на ПК/ноутбуке в той же сети и укажите его адрес (`http://192.168.x.x:8080/v1`), либо используйте on-device приложение с сервером (например, llama.cpp-сборка с поддержкой сервера). Вариант «LLM в оболочке APK» (llama.cpp JNI / MediaPipe) — следующий этап, интерфейс к нему уже подготовлен (`normai/llm/client.py`).

### Векторный поиск (опционально)

```bash
pip install onnxruntime tokenizers numpy
# положите в data/models/e5-small/: model.onnx + tokenizer.json
# (например, ONNX-экспорт intfloat/multilingual-e5-small с HuggingFace)
```

Без модели поиск работает на BM25 — это штатный режим.

## Сборка EXE и APK

| Платформа | Команда | Результат |
|---|---|---|
| Windows EXE | `tools\build_exe.bat` | `build\windows\...` |
| Android APK (Win) | `tools\build_apk.bat` | `build\apk\...` |
| Android APK (Linux/macOS) | `tools/build_apk.sh` | `build/apk/...` |

Под капотом: `flet build windows app/main.py` / `flet build apk app/main.py` (Flet сам поставит JDK 17 и Android SDK при первой сборке). Метаданные — в `pyproject.toml` (`[tool.flet]`).

## Структура проекта

```
normai/                  ядро (без UI — переиспользуется в CLI и приложении)
├── config.py            пути, настройки (data/settings.json)
├── db.py                SQLite: documents + clauses + FTS5
├── rag.py               поиск → (LLM-ответ со ссылками | результаты поиска)
├── cli.py               импорт/поиск/статус/вопросы
├── ingest/              загрузчики: norm-md-db, megаnorm, cntd, ФЦС, текст/HTML
├── search/              токенизатор+стемминг, BM25, опц. векторы, гибрид
├── status/              protect.gost.ru + api.faufcc.ru (бесплатно, без ключей)
└── llm/                 OpenAI-совместимый клиент (llama-server, Ollama…)
app/main.py              Flet-интерфейс (десктоп/веб/APK)
tools/                   сборка EXE/APK
tests/                   25 тестов: pytest
data/                    рабочие данные (в git не входит)
└── corpus/norm-md-db/   корпус (клон github.com/ivan-in-sky/norm-md-db)
```

## Тесты

```bash
pip install pytest
pytest -q          # 25 passed
```

## Правовой статус источников

- Тексты ГОСТ/СП/СНиП — официальные документы; авторское право на них не распространяется (ГК РФ ст. 1259 п. 6).
- Загрузчики соблюдают `robots.txt`, ставят паузы между запросами и указывают User-Agent.
- Статусы берутся из официальных реестров (Росстандарт, ФАУ «ФЦС»), а не из «серых» зеркал.
- Приложение распространяется как справочный инструмент; ответственность за применение норм — за специалистом.

## Дорожная карта

1. **APK**: on-device LLM (llama.cpp JNI) вместо внешнего endpoint.
2. **Энергетика**: ПУЭ, ПТЭЭС, СП 256.1325800, ГОСТ Р 50571, РД Ростехнадзора — дозагрузка в корпус.
3. **Проверка ссылок на НТД** (аналог «Нормааудита»): сверка списка ссылок в документе со статусами реестров.
4. **Импорт PDF** из files.stroyinf.ru (PyMuPDF, только десктоп).
5. **Оффлайн-обновления** статусов по расписанию.
