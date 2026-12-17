# local-doc-to-md

Локальный конвертер документов в Markdown. PDF, DOCX, HTML, TXT и изображения превращаются
в `.md` на вашем компьютере, без сети и без облачных сервисов.

Текст берётся напрямую из текстового слоя PDF и из офисных форматов. **OCR (Tesseract)
запускается только там, где без него нельзя** — на сканах, на страницах с нечитаемым текстовым
слоем и на крупных вставленных картинках. В каждом результате указано, откуда взят текст, а все
страницы и картинки, которые стоит проверить глазами, перечислены отдельно.

Актуальная версия — **0.1.1**. Список изменений — в [CHANGELOG.md](CHANGELOG.md), планы — в
[ROADMAP.md](ROADMAP.md). Лицензия — **AGPL-3.0-or-later**, текст в [LICENSE](LICENSE).

## Что делает программа

| Вход | Как извлекается текст | Когда нужен OCR |
|---|---|---|
| PDF | текстовый слой через PyMuPDF; `pdftotext -layout`, если он установлен и даёт лучшую раскладку | слов текстового слоя нет, слой нечитаемый или короче `min_page_chars` (40) и при этом не похож на обычные слова; крупные картинки на страницах с принятым слоем распознаются отдельно |
| DOCX | python-docx: абзацы, заголовки, списки, таблицы → Markdown-таблицы | картинки, встроенные в файл |
| HTML | стандартный парсер Python (`html.parser`); `<script>` и `<head>` пропускаются; `<table>` превращается в Markdown-таблицу | никогда |
| TXT | чтение как UTF-8 (с BOM) или windows-1251 | никогда |
| PNG, JPG, TIFF, BMP, WEBP | OCR | всегда |
| `.doc`, `.rtf`, `.xlsx`, `.odt`, `.eml` | не поддерживаются: попадают в отчёт со статусом `error` | — |

### Правила целостности текста (версия 0.1.1)

- **Без двойного OCR.** Картинки на странице, распознанной целиком, повторно не распознаются:
  они уже входят в отрендеренную страницу. Если они перечислены как отдельные изображения, они
  тоже считаются частью распознанной страницы (`covered`).
- **Поворот — только при необходимости.** Поворот (сначала 180°, затем ±90°) пробуется, лишь
  когда текст в обычном положении пустой, слишком короткий или не похож на слова. Читаемый
  результат никогда не распознаётся заново.
- **Короткий OCR не выбрасывается.** Результат по странице короче `min_ocr_chars` получает
  пометку `ocr-short`. Текст картинки короче 15 символов или с числом букв меньше
  `min_ocr_chars` сохраняется с пометкой `image-short` — сумма или код на штампе тоже текст.
- **Отклонённый текстовый слой сохраняется.** Если слой отбракован (слишком короткий или
  нечитаемый), а OCR недоступен, упал с ошибкой или ничего не нашёл, исходный слой всё равно
  попадает в Markdown: после явного предупреждения, под заголовком
  «Unconfirmed text layer, page N - manual check required» в блоке кода. Как достоверный текст он
  не подаётся.
- **Таблицы не редактируются.** Одинаковые строки DOCX сохраняются. Пустые ячейки HTML остаются
  на своих местах. Ячейка с абзацами или `<br>` остаётся в своей строке (переносы внутри ячейки
  становятся пробелами). Вложенная HTML-таблица уплощается в ячейку.
- **Пустая страница — только подтверждённая.** Страница PDF считается пустой (`empty`, статус
  `review`), только если на ней нет текстового слоя, картинок, векторных рисунков, а OCR ничего
  не нашёл. Страница с векторными рисунками и без текста получает статус `review`, а не `empty`.
  Сбой OCR (`ocr-failed`/`failed`) и «текст не найден» — разные результаты.

## Установка

Нужен Python 3.10 или новее (проверено на Windows 11 с Python 3.12; на Linux и macOS не
проверялось).

```bash
pip install "git+https://github.com/sadovnikovv/local-doc-to-md.git"
# с зависимостями для тестов:
pip install "local-doc-to-md[dev] @ git+https://github.com/sadovnikovv/local-doc-to-md.git"
```

`pip install "git+URL[dev]"` не работает: pip передаёт `[dev]` в git. Используйте форму PEP 508,
как выше.

Для разработки из клона:

```bash
git clone https://github.com/sadovnikovv/local-doc-to-md.git
cd local-doc-to-md
pip install -e .[dev]
pytest
```

### Внешние зависимости

| Зависимость | Когда нужна | Зачем | Лицензия |
|---|---|---|---|
| пакет Python `PyMuPDF` (`pymupdf`) | для PDF, обязателен | страницы, текстовый слой, рендер, извлечение картинок | **AGPL-3.0** или коммерческая лицензия Artifex |
| пакет Python `Pillow` | обязателен | открытие и поворот изображений; файлы-картинки | MIT-CMU |
| пакет Python `python-docx` (тянет `lxml`, `typing_extensions`) | для DOCX | абзацы, заголовки, таблицы | MIT (`lxml`: BSD-3-Clause) |
| программа `tesseract` (5.x) и языковые данные (`eng`, при необходимости `rus` и др.) | только для OCR | движок OCR; вызывается напрямую как процесс | Apache-2.0 |
| программа `pdftotext` (poppler) | необязательно | раскладка цифровых PDF | GPL-2.0+ (poppler); отдельная программа, не библиотека |
| старый `.doc` | не поддерживается | сохраните как `.docx` | |

Обёртки вроде `pytesseract` в зависимостях нет: Tesseract вызывается напрямую. HTML, метаданные
`--resume` и остальное работают на стандартной библиотеке Python (`html.parser`, `zipfile`,
`subprocess`, `hashlib`, `json`, `argparse`).

Без программы `tesseract` всё остальное работает: текстовые документы конвертируются, страницы,
которым нужен OCR, получают `skipped` и попадают в список «pages to review».

## Настройки

Приоритет: **явный флаг командной строки → переменная окружения → значение по умолчанию**.
Флаги, у которых есть только отрицательная форма (`--no-...`), не сбрасывают значения из
окружения. Чтобы переопределить переменную окружения на такую настройку, есть положительные флаги:
`--embedded-images`, `--rotations`, `--keep-page-numbers`, `--recursive`.

| Настройка | Флаг | Переменная окружения | По умолчанию | Смысл |
|---|---|---|---|---|
| языки OCR | `--lang` / `--ocr-lang` / `--ocr-languages` | `LOCAL_DOC_TO_MD_OCR_LANGUAGES` | `eng` | строка языков Tesseract, например `rus+eng` |
| папка tessdata | `--tessdata` | `LOCAL_DOC_TO_MD_TESSDATA_DIR` | Tesseract по умолчанию | папка с `*.traineddata` |
| путь к Tesseract | `--tesseract` | `LOCAL_DOC_TO_MD_TESSERACT_CMD` | PATH и обычные места установки | исполняемый файл |
| путь к pdftotext | `--pdftotext` | `LOCAL_DOC_TO_MD_PDFTOTEXT_CMD` | PATH | путь или `""`, чтобы отключить |
| разрешение рендера | `--dpi` | `LOCAL_DOC_TO_MD_DPI` | `300` | dpi для OCR |
| предел короткого слоя | `--min-page-chars` | `LOCAL_DOC_TO_MD_MIN_PAGE_CHARS` | `40` | более короткий слой уходит в OCR, если не похож на читаемые слова (`min_readable_chars`, по умолчанию 3 символа: «Page 1» остаётся текстом) |
| предел размера картинки | `--min-image-px` | `LOCAL_DOC_TO_MD_MIN_IMAGE_PX` | `150` | картинки меньше этого пропускаются |
| картинки на страницах с текстом | `--no-embedded-images` / `--embedded-images` | `LOCAL_DOC_TO_MD_OCR_EMBEDDED_IMAGES=false` | включено | распознавать ли картинки на страницах с принятым текстовым слоем |
| повороты | `--no-rotations` / `--rotations` | `LOCAL_DOC_TO_MD_TRY_ROTATIONS=false` | включено | пробовать ли поворот, если OCR в обычном положении не дал читаемого текста |
| номера страниц | `--drop-page-numbers` / `--keep-page-numbers` | `LOCAL_DOC_TO_MD_KEEP_PAGE_NUMBERS=false` | оставлять | удалять ли из OCR-текста отдельные строки-номера страниц |
| подпапки | `--no-recursive` / `--recursive` | — | включено | обходить ли подпапки при обработке папки |
| докачка | `--resume`, `--quick-hash` | — | выкл. | повторно использовать неизменённые результаты (см. ниже) |

Языки не зашиты в коде: по умолчанию `eng`, для русского укажите `--lang rus+eng`.
Команда `local-doc-to-md settings` печатает итоговые значения. Остальные поля `Settings`, которые
не вынесены в CLI: `min_layer_ratio` (доля букв среди непробельных символов, 0.35),
`max_rotation_attempts` (3), `min_ocr_chars` (20), `keep_working_files` (False — временные
папки конвертера удаляются).

## Диагностика: `doctor`

```bash
local-doc-to-md doctor
local-doc-to-md doctor --lang rus+eng --tessdata /path/to/tessdata
local-doc-to-md doctor --json
```

Что проверяется: версия Python; наличие пакетов `pymupdf`, `PIL`, `docx`; путь к Tesseract, его
`--version` (код возврата), список языков из `--list-langs` (код возврата, только stdout);
установлены ли запрошенные языки; наличие `pdftotext`. Stderr никогда не считается списком
языков.

Реальный вывод на тестовой машине (Tesseract 5.4.0, установлен только английский):

```
local-doc-to-md 0.1.1 | doctor
Python: 3.12.4 (Windows-11-10.0.26100-SP0)
  pymupdf  2.2
  PIL      12.3.0
  docx     1.2.0
Tesseract: C:\Program Files\Tesseract-OCR\tesseract.exe
  version: tesseract v5.4.0.20240606
  languages installed: eng, osd
  languages requested: eng
  tessdata: (Tesseract default)
pdftotext: C:\Program Files\Git\mingw64\bin\pdftotext.EXE
Default OCR language: eng | dpi: 300 | min page chars: 40
OCR: ready
Text documents (PDF with a text layer, DOCX, HTML, TXT): ready
Images / scans: ready
```

Когда нужной языковой модели нет (`doctor --lang rus+eng` там же):

```
  languages installed: eng, osd
  languages requested: rus+eng
...
OCR: NOT ready - language model(s) not found: rus (run `tesseract --list-langs`)
Text documents (PDF with a text layer, DOCX, HTML, TXT): ready
Images / scans: will be skipped or reported as needing OCR
```

Код возврата 0 — текстовые документы конвертируются и OCR готов; 1 — есть проблема. Если
`tesseract --version`, `--list-langs` или распознавание завершились с ошибкой, это считается
сбоем. В `--json` объект `ocr` содержит поля `available`, `reason` (`not-found` | `exec-error` |
`langs-unknown` | `missing-langs`), `languages_known`, `languages_installed`,
`requested_languages`, `error`, `tessdata_dir`; рядом `pdftotext`, `settings`,
`ok_for_text_documents`, `ok_for_ocr`, `problems`.

## Командная строка

```bash
local-doc-to-md convert report.pdf                      # один файл -> report_md/report.pdf.md
local-doc-to-md convert report.pdf -o out               # один файл в папку out
local-doc-to-md convert ./documents -o ./markdown --lang rus+eng   # папка, русский OCR
local-doc-to-md convert ./documents -o ./markdown --no-recursive   # только верхняя папка
local-doc-to-md convert ./documents -o ./markdown --resume         # докачка после добавления файлов
local-doc-to-md convert ./documents -o ./markdown --resume --quick-hash
local-doc-to-md convert ./documents -o ./markdown --json           # машиночитаемый отчёт в stdout
local-doc-to-md convert ./documents -o ./markdown -q               # без прогресса по файлам
local-doc-to-md settings
local-doc-to-md doctor --json
local-doc-to-md --version
```

Если `-o` не указан, результат пишется в соседнюю папку: `report_md/` для `report.pdf` или
`documents_md/` для папки `documents`. Папка результата не может совпадать с исходной папкой и
не может лежать внутри неё. Исходные файлы открываются только на чтение и никогда не изменяются.

Что печатает `convert` по ходу работы (пример):

```
[OK] scan.pdf | pages=1 ocr=[1] review=- | ocr_calls=1 | 0.5s
[REVIEW] blank.pdf | pages=1 ocr=- review=[1] | ocr_calls=0 | 0.0s

files=4 converted=4 up-to-date=0 errors=0 unsupported=0 | OCR calls=6 | 1.89 s
report: ...\out\00_report.txt
```

Метки прогресса: `OK`, `REVIEW`, `ERROR`, `ERR` (файл не обработан), `SKIP` (пропущен при
`--resume`). Код возврата: 0 — ошибок нет, 1 — были файлы со статусом `error`, 2 — неверные
аргументы или папки.

### Что лежит в папке результата

```
markdown/
├─ 00_report.txt          читаемая сводка (по блоку на файл)
├─ 00_report.json         та же сводка данными + итоги
├─ report.pdf.md          Markdown для documents/report.pdf
├─ report.pdf.report.json отчёт по файлу (метод, страницы, что проверить, картинки, число вызовов OCR)
└─ report.pdf.meta.json   метаданные для --resume: схема 2, отпечаток источника, настройки, окружение, версия
```

Подпапки повторяются. Если у двух источников в одной папке одинаковое имя с разным расширением
(`a.pdf` и `a.docx`), получаются `a.pdf.md` и `a.docx.md`. Каждый файл пишется во временный файл
в папке результата и встаёт на место одним атомарным переименованием:

- для PDF тело страница за страницей пишется во временный файл; затем заголовок пишется во второй
  временный файл, тело дописывается к нему кусками, и этот файл заменяет итоговый Markdown —
  резервной области под заголовок нет, ограничения длины заголовка нет;
- прерванный запуск не оставляет недописанный Markdown и файлы `.tmp_*`, прежние результаты
  остаются на месте.

### `--resume`: как решается, что файл можно пропустить

Файл пропускается, только когда совпадает всё сразу:

1. версия схемы метаданных (2) и версия конвертера;
2. отпечаток источника: SHA-256 всего файла и его размер (считается один раз на файл и
   переиспользуется для самой конвертации). С `--quick-hash` хэшируются только первые 4 МиБ,
   размер сравнивается отдельно;
3. отпечаток настроек — теперь включает `keep_page_numbers`; пути к программам в него не входят;
4. факты об окружении, записанные при конвертации (`environment`): установлены ли нужные
   языковые модели OCR (`ocr_available`, `ocr_languages`) и доступен ли `pdftotext`
   (`pdftotext`). Статус Tesseract проверяется один раз за запуск, не на каждой странице;
5. Markdown, `.report.json` и `.meta.json` существуют, читаются, не пусты, и отчёт внутри
   метаданных совпадает с отчётным файлом.

Поэтому изменённый файл с тем же именем и числом страниц конвертируется заново; смена
`--lang`, `--dpi`, `--drop-page-numbers` или доступности `pdftotext` переделывает затронутые
файлы. Пример: скан, обработанный с `--lang rus+eng` на машине без русской модели, получил
`review` (`skipped`); после установки `rus.traineddata` запуск с `--resume` конвертирует его
заново. Пропавший или повреждённый отчёт/метаданные считаются прерванной записью — файл
конвертируется заново.

## Программный интерфейс (Python API)

```python
from local_doc_to_md import Settings, convert_file, convert_path, render_markdown

# один файл, в память
doc = convert_file("scan.pdf")                      # по умолчанию Settings.from_env()
print(doc.status)                                   # ok | review | error
print(doc.pages_ocr, doc.pages_review)
print(doc.report())                                 # словарь: method, pages, review_kinds, images, stats
print(render_markdown(doc)[:500])                   # заголовок + тело

# со своими настройками
s = Settings(ocr_languages="rus+eng", dpi=300, min_page_chars=40)
doc = convert_file("scan.pdf", s)

# папка -> диск
summary = convert_path("documents", "markdown", settings=s, resume=True)
print(summary.ok, summary.totals)                   # files, converted, up_to_date, errors, ocr_calls, seconds
for o in summary.outcomes:
    print(o.kind, o.source, o.report.get("status"), o.report.get("pages_review"))
```

### Публичные функции и классы

| Имя | Где | Что делает |
|---|---|---|
| `Settings` | `local_doc_to_md` | неизменяемая датакласс-настройка. `Settings.from_env(env=None)` читает переменные `LOCAL_DOC_TO_MD_*`; `.merge(**overrides)` накладывает явные значения; `.fingerprint()` — словарь настроек, влияющих на результат (без путей к программам) |
| `convert_file(path, settings=None)` | `local_doc_to_md` | конвертирует один файл в память, возвращает `ConvertedDocument`. Обычные проблемы (повреждённый PDF, нет OCR) возвращаются через `.status`/`.error`, исключение не бросается |
| `convert_path(path, out=None, *, settings=None, recursive=True, resume=False, full_hash=True, on_result=None)` | `local_doc_to_md` | конвертирует файл или дерево папок на диск, возвращает `RunSummary`. `on_result` — необязательный обратный вызов `on_result(Outcome)` |
| `render_markdown(doc)` | `local_doc_to_md` | полный Markdown (заголовок + тело) для результата `convert_file` |
| `ConvertedDocument` | `result` | результат одного файла: `source_name`, `source_ext`, `size_bytes`, `status`, `method`, `note`, `notes`, `error`, `rows` (строки страниц), `blocks` (картинки DOCX), `stats`, `body`; свойства `pages_ocr`, `pages_review`, `images_ok`; `.report()` — словарь для JSON |
| `PageRow`, `Block`, `Stats` | `result` | строка страницы (`number`, `kind`, `chars`, `source`, `detail`, `blocks`), блок OCR вставки, счётчики (`ocr_calls`, `ocr_pages`, `layer_pages`, `pages`) |
| `Outcome`, `RunSummary` | `convert` | результат по файлу в папке (`kind`: `converted` / `up-to-date` / `error`, `source`, `output`, `report`, `reason`, `seconds`) и итог запуска (`out_dir`, `ok`, `outcomes`, `totals`, `report_path`) |
| `markdown_header(doc)`, `report_text(...)` | `convert` | заголовок Markdown и текст `00_report.txt` |
| `OCR`, `OCRStatus`, `OCRUnavailable`, `check(settings)`, `clean_ocr(text, keep_page_numbers=True)` | `ocr` | обёртка Tesseract: `OCR.recognize(путь)` (при сбое — `OCRUnavailable`; пустая строка = движок отработал, текста нет), `OCR.cleanup()`, `OCR.status`, `OCR.available`, `OCR.language_available()`; `check()` — статус для `doctor`; `clean_ocr` — нормализация пробелов без удаления коротких строк и дат |
| `PdfConverter`, `DocxConverter`, `html_to_markdown` | `pdf`, `docx_conv`, `html_conv` | конвертеры по форматам (пишут в поток); `assess_layer`, `text_likeness`, `rank_ocr`, `usable`, `layout_text`, `find_pdftotext` — вспомогательные функции PDF |
| `SCHEMA_VERSION`, `sha256_file`, `fingerprint`, `settings_key`, `check_existing`, `atomic_write_text`, `atomic_write_json` | `storage` | отпечатки, ключ настроек, атомарная запись, проверка готового результата |

Коды статуса документа: `ok`, `review`, `error`. `review` значит одно из двух:

- страница требует проверки — её тип не `layer`, `ocr` или `empty-layer`, плюс страницы
  `ocr-short`;
- картинке нужен OCR, но она не распознана — `image-short`, `image-empty`, `image-failed`,
  `skipped-no-ocr`.

С `--no-embedded-images` картинки намеренно не распознаются и `review` не вызывают.

## Формат Markdown и отчёт

Цифровая страница и скан в одном файле:

```markdown
# scan.pdf

- **source:** `scan.pdf`
- **type:** PDF, 6528463 bytes
- **pages:** 2
- **method:** text layer: 1 page; OCR: 1 page
- **pages to review:** none
- **pages with OCR:** 2

> Extracted offline. Text-layer parts are reproduced as extracted; parts marked OCR must be checked against the original.

---

## Page 1

Quarterly report 2026
Revenue grew in every region.

## Page 2

_[Page 2: OCR (Tesseract eng, dpi 300) - no text layer. Verify against the original.]_

Quarterly sales report 2026
Total amount 12500 EUR
Prepared for example use
```

Маркеры в Markdown:

| Маркер | Что значит |
|---|---|
| `_[Page N: OCR (Tesseract ..., dpi ...) - <причина>. Verify against the original.]_` | страница распознана целиком |
| `_[Image K on page N (...) - OCR of the visible part of the page, dpi 300. ...]_` | распознана картинка на странице с текстовым слоем (или её видимая часть) |
| `_[Page N: empty page - no text layer, no images, no vector drawings; OCR found no text]_` | подтверждённая пустая страница |
| `_[Page N: OCR returned no text, but the page contains vector drawing(s) (path) - it is NOT proven to be blank. ...]_` | на странице есть векторные рисунки, текст не найден |
| `_[... The rejected text layer is shown below for MANUAL CHECKING ONLY ...]_` и далее `#### Unconfirmed text layer, page N - manual check required` | отклонённый слой, сохранён для ручной сверки |
| `_[Page N: OCR is unavailable (...)]_`, `_[Page N: OCR failed (...)]_`, `_[Page N: the page could not be processed (...)]_` | OCR недоступен, упал или страница не обработалась |
| `_[Image K on page N: could not be read (...)]_`, `... OCR returned no text ...` | проблема с картинкой |

Типы страниц в отчёте (поле `kind`):

| `kind` | Значение |
|---|---|
| `layer` | текст из текстового слоя (принят) |
| `ocr` | текст OCR принят |
| `ocr-short` | текст OCR короче `min_ocr_chars` — сохранён, помечен |
| `unreadable` | текст OCR не похож на читаемый |
| `review` | на странице есть картинки или векторные рисунки, а OCR текста не нашёл |
| `empty` | подтверждённая пустая страница |
| `empty-layer` | принятый слой состоит только из пробелов |
| `ocr-failed` | сбой движка OCR |
| `failed` | страница не обработалась |
| `skipped` | нужен OCR, но он недоступен (отклонённый слой сохранён для ручной проверки) |

Статусы картинок (поле `images` в отчёте): `recognised`, `short` (`image-short`), `no-text`
(`image-empty`), `failed` (`image-failed`), `ocr-unavailable` (`skipped-no-ocr`), `covered`.
Если какая-то картинка входит в проблемные, в JSON-отчёте появляются `"images_ok": false`,
`"images_note"` и общий `"note"`.

Пример `00_report.txt` (реальный прогон 0.1.1 на синтетическом наборе из шести файлов):

```
local-doc-to-md 0.1.1 | ocr_languages=eng dpi=300 min_page_chars=40 try_rotations=True ocr_embedded_images=True

TOTAL: files=6 converted=6 up-to-date=0 errors=0 | OCR calls=8 | 2.15 s

ok | digital_multi.pdf | text layer: 3 pages | digital_multi.pdf.md
    pages with OCR: none
    pages to review: none
review | empty.pdf | not extracted: 1 page | empty.pdf.md
    pages with OCR: none
    pages to review: 1 (1=empty)
ok | mixed.pdf | text layer: 1 page; OCR of 1 embedded image | mixed.pdf.md
    pages with OCR: none
    pages to review: none
ok | scan.png | OCR of an image file (Tesseract) | scan.png.md
    note: OCR of an image file - verify against the original
ok | scan_1page.pdf | OCR: 1 page | scan_1page.pdf.md
    pages with OCR: 1
    pages to review: none
ok | table.docx | python-docx (paragraphs, tables); OCR of 1 embedded image(s) | table.docx.md
```

Строки `note: ... embedded image(s) need OCR but were not recognised ...` появляются у файла,
если картинка не распознана (см. выше).

## Локальность

В пакете нет обращений к LLM, HTTP-клиента и телеметрии. Внешние программы, которые он запускает:
`tesseract` и (необязательно) `pdftotext`, обе локальные. HTML разбирается стандартным парсером
без загрузки чего-либо, включая внешние стили, картинки и скрипты. Исходные файлы открываются
только на чтение; результаты пишутся только в папку, указанную в `-o`.

## Проверенное окружение и тесты

Измерено на Windows 11, Python 3.12.4, PyMuPDF 2.2, Pillow 12.3.0, python-docx 1.2.0,
Tesseract 5.4.0 (английская модель), pdftotext 4.00:

```bash
pip install -e .[dev]
pytest            # 74 passed, 2 skipped (тесты с POSIX-заглушкой tesseract)
```

| Набор тестов | Что проверяется |
|---|---|
| `tests/test_formats.py` | цифровой PDF остаётся на текстовом слое без вызовов OCR; номера страниц сохраняются; короткий читаемый слой — текст, а не скан; пустая страница; таблица DOCX → таблица Markdown; HTML игнорирует скрипты/стили и превращает таблицы; TXT в UTF-8 и CP1251; колонки `pdftotext -layout` |
| `tests/test_ocr_pdf.py` | страница-скан = ровно 1 вызов Tesseract (картинка страницы не распознаётся заново); повороты; повёрнутый сканированный PDF; смешанная страница = текстовый слой + OCR только картинки; картинки можно отключить; OCR картинки в DOCX; без Tesseract текстовые файлы не блокируются |
| `tests/test_no_ocr.py` | текстовые страницы не вызывают OCR; сканы без Tesseract получают `skipped`; повороты не пробуются для хорошего текста и пробуются для бессмыслицы; сбой `pdftotext` и расхождение числа страниц выводятся в отчёт, текст берётся из PyMuPDF |
| `tests/test_resume_cli.py` | `--resume` пропускает неизменённые файлы; замечает изменённый источник (то же имя, то же число страниц, восстановленное время изменения); смена настроек; `--quick-hash`; запрет пересечения папок; повреждённый PDF → `error`; CLI `convert`/`doctor`/`settings` |
| `tests/test_regressions_011.py` | исправления 0.1.1: кириллическое имя и скан на 200 страниц (заголовок > 800 символов) сохраняют `## Page 1`; заголовок > 4000 символов; атомарная публикация из заголовка и тела кусками; пустые ячейки HTML, ячейка с абзацами/`<br>`, вложенная таблица; одинаковые строки DOCX остаются; короткий OCR картинки сохраняется и помечается (PDF и DOCX); отклонённый слой сохраняется и помечается, когда OCR нет или он упал; коды возврата Tesseract и stderr не считается языками; отдельная временная папка на вызов и её удаление после ошибки/тайм-аута; векторная страница против пустой; сбой/недоступность OCR картинки → `review` и JSON; флаги CLI против окружения; `keep_page_numbers` в ключе; повтор после появления русской модели; повтор при переключении pdftotext; проверка Tesseract раз за запуск; быстрый хэш читает только 4 МиБ, файл хэшируется один раз; пропавшие/повреждённые результаты и прерывание записи; пустая страница внутри вывода `pdftotext`; раскладка предпочитается при одинаковых словах; после неудачного открытия PDF не остаётся временной папки |

### Замер на синтетическом наборе

Десять сгенерированных файлов (цифровой PDF на 3 страницы, скан на 3 страницы с одной
перевёрнутой, скан на 1 страницу, скан-PNG, смешанная страница, страница с коротким текстом,
пустая страница, DOCX с таблицей, HTML, TXT):

| Запуск | Файлов | Конвертировано | Вызовов OCR | Время |
|---|---|---|---|---|
| первый (холодный) | 10 | 10 | 7 | 2,5 с |
| `--resume`, ничего не изменилось | 10 | 0 | 0 | 0,00 с |

Пустая страница завершилась со статусом `review`. Цифры относятся только к этой машине и этим
синтетическим файлам; для реальных сканов это не обещание скорости.

## Ограничения

- `.doc`, `.rtf`, `.xlsx`, `.odt`, `.eml` попадают в отчёт как неподдерживаемые (сохраните как `.docx`).
- Таблицы на сканах возвращаются обычным текстом OCR, структура не восстанавливается.
- Смешанные языки страницы зависят от строки языков Tesseract (`rus+eng` и т. п.); используются
  только установленные модели.
- Зашифрованные PDF с паролем и повреждённые PDF дают `error`.
- Повтор по повороту опирается на эвристику; страница может остаться повёрнутой, если перевёрнутый
  текст похож на слова. Откройте изображение страницы или поверните PDF и запустите снова.
- `--quick-hash` хэширует только первые 4 МиБ (плюс размер), поэтому изменение глубоко внутри
  большого файла может не заметиться.
- Картинка, целиком закрытая принятым текстом слоя, получает `covered` и не распознаётся.
- Пустая страница внутри файла получает `empty`; вывод `pdftotext` делится так, что конечный
  перевод страницы относится к последней странице, а не к лишней.
- Имена выходных файлов: `<имя>.md`, `<имя>.report.json`, `<имя>.meta.json`.
- Проверено только на Windows 11 с указанными версиями; Linux и macOS не запускались.
- Сценария GitHub Actions нет; команды для запуска есть в этом README и в [ROADMAP.md](ROADMAP.md).

## Частые проблемы

| Симптом | Причина | Что делать |
|---|---|---|
| `OCR: NOT ready - tesseract executable not found` | Tesseract не в PATH | установить Tesseract или указать `--tesseract C:\...\tesseract.exe` / `--tessdata <папка>` |
| `OCR: NOT ready - language model(s) not found: rus` | нет языковой модели | установить `rus.traineddata` (например `tesseract-ocr-rus`), указать `--tessdata` на его папку |
| страницы-сканы стали `skipped` | OCR недоступен или нет языковой модели (видно в `doctor`) | см. выше |
| у отклонённого слоя пометка «MANUAL CHECKING ONLY» | слой нечитаем, а OCR ничего не нашёл | посмотреть изображение страницы; сохранённый слой — не надёжный текст |
| картинка указана как `image-short` | OCR картинки дал несколько символов | сохранено намеренно; сверьте с оригиналом |
| примечание `pdftotext is not installed` | нет poppler; слой берётся из PyMuPDF | установить poppler или не обращать внимания |
| `error: output folder must not overlap the source folder` | `-o` указывает внутрь входной папки | выбрать другую `-o` |
| `--resume` переделывает файлы | изменился источник, настройки, окружение, версия или схема; либо пропал/повредился выходной файл | это ожидаемо; ничего делать не нужно |
| в PowerShell/cmd «кракозябры» вместо кириллицы | кодовая страница консоли | `chcp 65001` или переменная `PYTHONUTF8=1` |

## Что ещё нужно сделать, чтобы улучшить программу

Краткий список; подробнее — в [ROADMAP.md](ROADMAP.md). Новые форматы, тяжёлые модели, облачные
API и телеметрию добавлять не планируется.

1. **Кэш OCR одинаковых картинок.** Один и тот же штамп или шапка на сотнях страниц сейчас
   распознаётся каждый раз. Кэш по хэшу отрендеренной области сэкономит вызовы Tesseract на
   длинных документах.
2. **Ускорить поиск масок в PDF.** `PdfConverter._is_soft_mask` перебирает все xref для каждой
   картинки-кандидата. Стоит один раз на документ собрать набор xref-масок.
3. **Выборочный повтор `review`.** Флаг вроде `--redo-review`, который переделывает только файлы
   со статусом `review` — например, после установки лучшей языковой модели или доработки
   эвристик OCR. Сейчас `--resume` переделывает файл при смене окружения, настроек, источника
   или версии.
4. **CI (GitHub Actions).** Запуск `pytest` на Windows с Tesseract и проверка на Linux; сейчас
   Linux и macOS не проверялись.
5. **Перевод служебных строк.** Заголовок Markdown, маркеры страниц и отчёты сейчас на английском
   языке (так задумано для совместимости с инструментами); при необходимости — русская
   локализация вывода.
6. **Извлечение структуры из сканов** (таблицы, колонки) и **поддержка `.xlsx`/`.odt`** — вне
   плана 0.1.1, только если появится запрос.

## Лицензия

**AGPL-3.0-or-later** — см. [LICENSE](LICENSE). Лицензия совместима с условиями AGPL у PyMuPDF:
тот, кто распространяет или запускает изменённую версию как сетевой сервис, обязан опубликовать
исходный код. Artifex также продаёт коммерческую лицензию PyMuPDF, если AGPL не подходит для
конкретного применения.

Зависимости сохраняют свои лицензии (таблица выше): `pymupdf` AGPL-3.0 / коммерческая, `Pillow`
MIT-CMU, `python-docx` MIT, `lxml` BSD-3-Clause, Tesseract Apache-2.0, poppler `pdftotext` GPL
(отдельная программа, вызывается процессом, не компонуется). `pytesseract` больше не входит в
зависимости. Код написан для этого репозитория; сторонние исходные файлы не копировались.
Языковые модели Tesseract устанавливает пользователь, в репозиторий они не входят.
