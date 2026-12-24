# Корпус по тематическим пакетам

Каталоги вида `corpus/<pack>/` содержат markdown-документы нормативов
(формат norm-md-db: frontmatter + пункты). Импорт:

```bash
python -m normai.cli pack-import tepl_seti     # пакет «Тепловые сети»
python -m normai.cli import-md corpus/tepl_seti # то же вручную
```

## tepl_seti — Проектирование тепловых сетей (акцент)

| Документ | Статус | Источник полного текста |
|---|---|---|
| **СП 124.13330.2012** «Тепловые сети» (актуал. ред. СНиП 41-02-2003, ред. 14.10.2024) | действует | [meganorm.ru](https://meganorm.ru/mega_doc/norm_update_01052025/normy/0/sp_124_13330_2012_svod_pravil_teplovye_seti.html), [docs.cntd.ru/document/1200095545](https://docs.cntd.ru/document/1200095545) |
| СНиП 2.04.07-86\* «Тепловые сети» | **отменён** (01.09.2003) | [meganorm.ru](https://meganorm.ru/mega_doc/norm/normy/0/snip_20407-86_teplovye_seti.html) |
| СП 61.13330.2012 «Тепловая изоляция оборудования и трубопроводов» | действует | [docs.cntd.ru/document/1200091050](https://docs.cntd.ru/document/1200091050) |
| СП 60.13330.2016 «Отопление, вентиляция и кондиционирование» | действует | docs.cntd.ru / meganorm.ru |
| СП 73.13330.2016 «Внутренние санитарно-технические системы зданий» | действует | docs.cntd.ru / meganorm.ru |
| СП 265.1325800.2016 «Коллекторы коммуникационные» | действует | megаnorm.ru |
| ГОСТ 30732-2020 «Трубопроводы с пенополиуретановой изоляцией» | действует | standartgost / ФГИС |

В файлах — ключевые разделы, извлечённые из открытых публикаций (официальные
документы, ГК РФ ст. 1259 п. 6). **Полные тексты и таблицы (в т.ч. приложение А
СП 124 «Расстояния…») импортируйте с источников выше**, когда есть сеть:

```bash
python -m normai.cli import-meganorm --catalog sp --limit 30
python -m normai.cli import-cntd https://docs.cntd.ru/document/1200095545
```
