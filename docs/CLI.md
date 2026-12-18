# Команды Cutonaut

`--project DIR` задаёт папку проекта. CLI ищет `project.json` в текущей папке и её родителях. `--json` доступен до или после имени команды. Вся команда помещается в одну строку, пути с пробелами заключаются в кавычки. `cutonaut COMMAND --help` показывает параметры.

| Команда | Основное применение |
|---|---|
| `guide` | Встроенное руководство для агента. Markdown по умолчанию, поле `guide` с `--json` |
| `schema [KIND]` | Список видов документов или полная JSON Schema из установленного пакета |
| `examples [NAME]` | Список примеров или полный шаблон CEP из установленного пакета |
| `doctor [--test-asr] [--model DIR] [--device auto\|cpu\|cuda] [--allow-cpu-fallback]` | Пробы FFmpeg и кодировщиков, обнаружение GPU, локальные модели и DLL. С `--test-asr` выполняет короткий инференс |
| `prepare-asr MODEL [--allow-download]` | Находит локальную модель (`tiny`, `base`, `small`, `large-v3-turbo`). С флагом разрешает загрузку недостающей модели |
| `init [DIR] [--id ID] [--media FILE]` | Создать проект и при необходимости импортировать записи сразу |
| `import FILE [FILE ...] [--kind source\|video\|audio\|image\|lut3d]` | Зарегистрировать локальный ресурс. `--id` и `--label` для одного файла, `--stream N` выбирает звуковые дорожки |
| `assets` | Список ID, длительностей, потоков и отпечатков |
| `analyze [--input FILE] [--source ID] [--model DIR] [--device auto\|cpu\|cuda]` | Пакетный анализ. Незарегистрированные `--input` импортируются автоматически. При пустом реестре поддерживается папка `media/` в проекте. Для одного источника `--stream N` выбирает нужные аудиопотоки |
| `export [ANALYSIS_ID] [--protocol 1.0\|1.1\|1.2]` | Manifest, текстовый обзор, capabilities и схема для редактора |
| `evidence REQUEST [--allow-media]` | Текстовые данные по диапазону, локальные фрагменты и контактный лист при наличии разрешения |
| `event-card save/get/list` | Создать, обновить или прочитать необязательные карточки с привязкой к evidence |
| `capabilities` | Версии, зарегистрированные ассеты, работающие аппаратные профили и каталог поддерживаемого подмножества |
| `validate [PLAN]` | Структурная и семантическая проверка с расчётом таймлайна |
| `compile [PLAN]` | Сохранить план и вычисленное отображение времени |
| `preview [PLAN] [--start-ms N] [--end-ms M]` | Предпросмотр всей композиции или диапазона. Длинная сторона не более 640 px |
| `render [PLAN] [--output FILE] [--encoder auto\|cpu\|nvenc] [--no-cpu-fallback]` | Итоговый MP4, измерения и отчёт. Планы по умолчанию читаются из `edit_plan.json` |
| `inspect TARGET` | Реестр по ID, чтение локального JSON или технический разбор медиа |
| `status` | Идентификаторы завершённого анализа, планы и отчёты |

После `Ctrl+C` повторите команду. Завершённые результаты хранятся отдельно от временных файлов. При рендере проверяются свободное место и идентичность источников. Готовый MP4 публикуется после QC. Исторические версии хранятся под отдельными ID.

Для передачи схемы либо шаблона в валидатор вызывайте команду без `--json`. Ключ `--json` добавляет поле `ok` к ответу и возвращает структурированные ошибки.

## Компактный JSON и совместимость

Рабочие команды по умолчанию печатают компактную сводку в одну строку.
В режиме `--json` stdout содержит один JSON-документ с полем `ok`. Ошибки
сохраняют коды выхода и диагностические поля, а прогресс идёт в stderr.
Добавьте `--full` до или после имени команды, чтобы получить прежнюю подробную
структуру и форматирование. Например, `cutonaut validate PLAN --json --full`
возвращает встроенный `timeline`. Форматы CEP и файлы пакетов сохраняют свою
структуру. `guide`, `schema KIND` и `examples NAME` по-прежнему возвращают
явно запрошенные документы целиком.

| Команды | Сводка и подробности |
|---|---|
| `validate` | Длительность, кадры, отсчёты, число элементов, диагностика и `validation_file` с полной картой в `cache/validation/`. Компактная проверка пишет этот локальный кеш, сохраняя исходный план и не создавая ревизию. `validate --full` возвращает карту сразу и не пишет этот файл. |
| `compile` | Та же сводка с `compiled_file`. Ревизия и полная карта сохраняются в `plans/` и `compiled/`. |
| `preview`, `render` | MP4, статус, параметры видео, звуковые метрики, диагностика и созданные артефакты. Подробный JSON доступен в `report_file`. При ошибке этот путь есть в диагностике, если отчёт удалось записать. |
| `analyze` | ID, статусы возможностей, показатели обработки и `manifest_file` с покрытием и блоками анализа. |
| `export` | ID, объём, число источников и частей, пути к манифесту, каталогу возможностей и схеме. Файлы обзора перечислены в манифесте. |
| `evidence` | Статус, предупреждения и имена файлов для каждого элемента. Полный `response_file` и материалы лежат в `package`. |
| `init`, `import` | Путь проекта и ID источников при инициализации, ID и типы ресурсов при импорте. Метаданные импорта доступны через `assets` или `import --full` при самом импорте. |
| `doctor`, `capabilities` | `doctor` сохраняет итоги проверок и их диагностику. `capabilities` возвращает версии и число ресурсов каталога. Для отдельных разделов используйте `--fields`, для всего каталога — `--full` или файл из `export`. |
| `status`, `assets`, `inspect` | Состояние проекта, страница ресурсов или сводка локального артефакта. Подробности доступны по запросу. |

### Выбор данных и страницы

```powershell
cutonaut -p PROJECT assets --fields id,kind,label --limit 10 --offset 0 --json
cutonaut -p PROJECT status --collection plans --limit 10 --json
cutonaut -p PROJECT inspect FILE --collection timeline --fields item_id,output_start_ms --limit 10 --json
cutonaut -p PROJECT inspect FILE --fields plan_id,duration_ms --json
cutonaut capabilities --fields features.composition.video_effects --json
```

`--fields` принимает имена через запятую. Точки выбирают вложенные ключи,
например `hardware.ffmpeg`, и такое же имя возвращается в результате. Для
`assets` и страниц `inspect` выбор применяется к каждой записи. Если поля
отсутствуют в выбранных записях, команда возвращает `UNKNOWN_FIELD`. Для
`inspect` выберите массив через `--collection`. Используйте `.` для массива
в корне документа. `status` поддерживает коллекции `analyses`, `plans` и
`reports` и возвращает `latest_analysis_id` в сводке. `assets` сортируется по ID,
`status` по именам, а `inspect` использует порядок исходного массива.

Размер страницы по умолчанию 25, доступный диапазон 1–100. `page.total` обозначает
размер коллекции, `page.next_offset` задаёт следующий `--offset` или равен
`null` в конце. Между вызовами страницы отражают текущее состояние проекта.
`--full` применяется отдельно от выбора полей и пагинации. Команды читают
локальный JSON целиком перед выбором страницы.

Для `analyze` уточняйте бэкенд флагом `--device auto|cpu|cuda` и разрешайте
переход на CPU при неудачной пробе в режиме auto через `--allow-cpu-fallback`.
Смотрите `features.transcript.devices` в компактном ответе и манифесте.

### Audio survey

`survey-audio SOURCE_ID [--model DIR] [--device auto|cuda|cpu] [--language CODE] [--allow-cpu-fallback]` samples all registered audio streams across the source. It reports mono RMS and peaks in dBFS and the fraction below −50 dBFS. An exact mono match in sampled intervals is a duplicate candidate. Speech examples require explicit local weights. Review the report and choose streams independently for ASR and the mix.

### Analytics cache maintenance

`cache info [--group GROUP]` tallies derived files. `cache prune [--group GROUP] --max-bytes N` evicts oldest writes within the chosen groups, or across all managed groups when omitted. Groups are `visual`, `audio`, `asr`, `frames`, `local`, `validation` and legacy `metrics`. Analysis IDs and exported bundles survive eviction. Analysis-backed evidence or export reports a missing checkpoint when referenced data has been pruned. Rerun the same analysis to regenerate it and use the returned ID. Refresh is repeatable and applies only to requested computations.

Source SHA-256 permits identical content to reuse source-independent checkpoints within the same project. Projects keep separate cache roots to preserve ownership, retention and locking boundaries. Validation details and exported evidence bundles remain project-specific.

### Local evidence without an analysis revision

`examples local-evidence-request` returns a batch template. With `analysis_id` omitted, registered IDs and half-open SOURCE intervals drive local extraction. The CLI returns statuses and relative artifacts next to `response_file`. `word_transcript` runs local ASR for the selected stream using `--model DIR` or the installed model selection, with `--device`, `--language` and `--allow-cpu-fallback` available. `audio_metrics` reports local RMS/peak and EBU R128. `event_list` reports sampled scene changes. `frame` returns the first decoded video frame inside the interval. Contact-sheet cells list requested positions and actual presentation timestamps, and empty trailing cells have null decoded times. Audio and video excerpts accept an isolated audio stream. Excerpts use the requested source range and the format's frame/sample boundaries.

Media extraction requires `--allow-media`. Each local non-sheet interval is limited to 60 seconds, and a batch of up to 20 items permits 300 seconds of non-frame/sheet intervals and 120 requested frames, with up to 60 per sheet. Output is capped at 128 MiB. Including `analysis_id` retains revision-backed evidence.

### Semantic Zoom

`export ANALYSIS_ID [--allow-media]` includes `overview_file`. Each source has up to 24 bins covering its full duration and the index points to the analysis manifest for review parts. Audio window and transcript counts are assigned by start time. An optional private media bundle adds up to 12 overview frames per video source. The default export uses its own text-only directory.

Local `evidence` uses explicit SOURCE intervals. Ask for adjacent intervals in the same batch for context. For up to 10 seconds per item and 60 seconds total, set top-level `"detail": "exact"` and omit `analysis_id`. Audio metrics and pause detection use 20 ms windows. `event_list` includes scene-change candidates evaluated on native video frames and quiet spans of at least 80 ms on the selected audio stream. The default audio stream is the first configured stream. Exact contact sheet steps go down to 20 ms with the same 60-frame per sheet and 120-frame per batch caps. `word_transcript` uses the existing local word-timed ASR. These technical signals depend on encoding, sample/window grids, source frame rate and detector thresholds.

### Adaptive ASR

A `transcript_comparison` item takes `id`, `type`, `source_id`, `stream_index`, `start_ms` and `end_ms`. Use the baseline `analysis_id` in the request and a fresh `request_id`. The item writes both versions with ASR provenance and whitespace-token similarity after case folding. A token midpoint decides inclusion in the similarity calculation. Both empty readings yield null. A single loaded alternative model handles cache misses in a batch. Select weights with `--model`, device with `--device`, language with `--language` and Faster Whisper’s initial prompt with `--prompt`. The global revision remains available through `word_transcript`. Local limits are 60 s per item and 300 s per batch. Exact comparisons use the same baseline ID and the 10 s/60 s limits. Exact requests with an analysis ID allow comparison, audio-event and visual review items, including adaptive sheets. Flags are word probability below 0.5, average log probability below −1, or no-speech probability at least 0.6. Scores are uncalibrated.

### Audio-event evidence

Use `audio_events` with a registered source, half-open SOURCE range and audio stream index. Use `--refresh audio` to recompute its checkpoint. Quiet spans use mono RMS below −50 dBFS (500 ms local, 80 ms exact). Level changes compare adjacent 250 ms or 20 ms RMS windows with a 12 dB threshold and at least one window at or above −40 dBFS. Near-full-scale means at least 1% of the mono samples in a window reach absolute amplitude 0.999. Spectral balance compares two consecutive 250 ms FFT frames on either side of a boundary, using four broadband energy shares. These measurements include speech, music, noise and padding or edits where present. Optional baseline ASR flags depend on the selected stream’s original transcription. Windows at item boundaries lack neighboring context. The exact limits remain 10 s per item and 60 s per batch.

### Visual activity evidence

Use `analyze --visual-review` for optional global luma summaries and up to 12 representatives. On `export --allow-media` those representatives populate the labeled overview sheet. `visual_metrics` accepts an optional `video_stream_index` and `representatives` count (1–24, default 8). `adaptive_contact_sheet` takes the same stream selector and a required `max_frames` budget (1–24). It spends up to half of the budget on strong changes and their neighbors, then covers the rest of the interval. Use `--refresh visual` to recompute the measurements and `--refresh frames` to recreate thumbnails.

The detector compares downscaled 96×54 8-bit luma images. Global and local modes take source frames about 250 ms apart or less frequently, depending on frame rate. Exact mode uses native presentation times and caps the scan at 2,400 decoded frames. Black requires 98% of pixels at or below 16. Static requires normalized mean absolute luma difference at or below 0.005. Repeated means pixel-identical at detector resolution. Runs span from the first to the last qualifying sample and require at least 500 ms between them. A gap above 500 ms ends a run. Strong changes use a luma difference of at least 0.10. These values depend on downsampling, frame gaps and sample boundaries. Inspect the sheet index for exact decoded times and selection reasons.

### Event cards

`event-card save card.json` creates a card when `revision` is absent or 0. For a replacement, set `revision` to the stored value. The command increments it after validation and rejects stale writes. Save targets of relationships before adding links. References use the IDs of a published evidence response and an available item in it. A reference can point to evidence from another SOURCE range or another source. Keep that evidence bundle with the project. Agent annotations and suggested links include qualitative uncertainty. The engine validates references and ranges. It does not evaluate the truth of an annotation or relationship.

`event-card list` supports `--source ID`, overlap filtering with `--start-ms N --end-ms N` for one source, `--offset`, `--limit` and `--fields`. Use `event-card get CARD --full` for the whole document. Remove the CLI’s top-level `ok` field before saving edited JSON. Cards belong to `event-cards/` in the project. Cache maintenance leaves them intact. There is one current revision per card.

### OUTPUT evidence and cut review

`review-cuts PLAN --count 10 --offset 0 --radius-ms 1250 --json` pages through compiled source and retime boundaries on the output frame grid. `--card ID` is repeatable. `evidence REQUEST --plan PLAN` accepts a dedicated `output_review` batch, with request `plan_id` and per-item `start_ms`, `end_ms`, optional `card_ids`. Read the item timeline JSON for mappings, estimated word times, card coverage, warnings and cache counters. `--allow-media` adds up to three PNGs and a floating-point WAV per item. The 10 s item and 60 s batch limits apply to both commands. The review uses decoded review-resolution video and post-bus audio. Coverage measures source intervals represented somewhere in the draft and can include overlapping or obscured elements. Warning thresholds are fixed technical heuristics.

### Evidence OUTPUT и проверка склеек

`review-cuts PLAN --count 10 --offset 0 --radius-ms 1250 --json` проверяет границы исходных фрагментов и retime на выходной кадровой сетке. Ключ `--card ID` можно повторять. `evidence REQUEST --plan PLAN` принимает отдельный пакет `output_review` с `plan_id` запроса и полями `start_ms`, `end_ms`, необязательным `card_ids` каждого элемента. JSON участка содержит сопоставление шкал, оценочные таймкоды слов, сохранность карточек, предупреждения и счётчики кэша. `--allow-media` добавляет до трёх PNG и WAV с плавающей точкой на участок. Для обеих команд действуют лимиты 10 с на участок и 60 с на пакет. Используются декодированное видео обзорного разрешения и звук после шин. Покрытие учитывает присутствие диапазона в любом месте черновика, включая перекрытые слои. Пороги предупреждений фиксированы.

### Batch comparison / Пакетное сравнение

`preview-batch A.json B.json --start-ms 1000 --end-ms 6000 [--audio-only] [--encoder cpu|nvenc]` validates 2–8 complete plans, publishes into `export/comparisons` and returns `comparison_file`. Both ends use the common frame grid. The default window is up to 5 s, the explicit maximum is 60 s. Variants must share an FPS and audio profile, plus preview dimensions when using video. MP4 uses a fixed encoder and review quality with AAC. WAV uses float PCM. Both carry the pre-master mix for stable level comparisons. The manifest includes per-variant digests, cache counters and times.

Команда проверяет 2–8 полных планов, сохраняет пакет в `export/comparisons` и возвращает `comparison_file`. Границы окна привязаны к общей кадровой сетке. Окно по умолчанию до 5 с, явный максимум 60 с. У вариантов должны совпадать FPS, аудиопрофиль и размеры обзорного кадра при сравнении видео. MP4 использует фиксированный кодировщик, обзорное качество и AAC, WAV использует PCM с плавающей точкой. В обоих случаях используется микс до мастеринга для сравнения уровней. Манифест содержит хеши, счётчики кэша и время для каждого варианта.

### Audio preflight / Проверка аудио перед рендером

`audio-preflight PLAN [--start-ms MS --end-ms MS] [--bus ID] [--voice-target-lufs LUFS] [--allow-media]` mixes the range and checks decoded AAC with the render's mastering settings. The report saves original-stream metrics over the used SOURCE fragments, optional post-bus/pre-master metrics, 400 ms pre-master RMS change warnings and gain constraints. Source-level suggestions compare the requested LUFS with the raw stream, independent of placement, pan and other channels. Full-range results are needed to predict full-range mastering.

Команда `audio-preflight PLAN [--start-ms MS --end-ms MS] [--bus ID] [--voice-target-lufs LUFS] [--allow-media]` сводит выбранный диапазон и проверяет декодированный AAC с настройками мастеринга рендера. Отчёт сохраняет метрики потоков на использованных фрагментах SOURCE, дополнительные метрики после шин до мастеринга, предупреждения об изменениях RMS в окнах 400 мс и ограничения усиления. Поправки уровня основаны на LUFS исходного потока, независимо от размещения, панорамы и других каналов. Для прогноза мастеринга всего ролика проверяйте весь диапазон.

### Performance profile / Измерение производительности

`--profile` adds `performance` to analysis, evidence, cut review, previews, preflight, render and doctor results. Timings are inclusive wall time and nested stages can overlap. Backend labels distinguish the output encoder, CPU composition/mixing and actual ASR inference. Peak RSS is for the running Python process. On supported Unix systems the highest RSS of completed children is also reported. On CUDA ASR runs a worker VRAM snapshot is included when NVIDIA reports per-process usage. WDDM may return an unavailable value.

`--profile` добавляет `performance` к результатам анализа, evidence, проверки склеек, предпросмотров, аудиопроверки, рендера и doctor. Измеряется фактическое время, включая вложенные стадии. Backend кодировщика, CPU-композиции/сведения и ASR указывается раздельно. Пиковый RSS относится к текущему процессу Python. На поддерживаемых Unix дополнительно сообщается максимальный RSS завершённых дочерних процессов. Для CUDA ASR выводится снимок VRAM рабочего процесса, если драйвер NVIDIA сообщает данные по процессам. В WDDM значение может отсутствовать.

### Editing topics / Темы монтажа

Run `cutonaut guide topics` for the editing index, then `cutonaut guide topics sound` (or `--language ru`) for one topic. `cutonaut examples sound-bridge` gives a CEP 1.2 J/L-cut plan. Bind the project, analysis, source and stream IDs to a local recording at least three seconds long.

Вызовите `cutonaut guide topics`, чтобы увидеть темы, затем `cutonaut guide topics sound --language ru`, чтобы прочитать один раздел. `cutonaut examples sound-bridge` выводит план CEP 1.2 с J/L-склейками. Подставьте ID проекта и анализа, ID записи длительностью от трёх секунд и номера её потоков.

### CEP operation catalog / Каталог операций CEP

Use `cutonaut catalog`, then `cutonaut catalog picture --protocol 1.2`. Request one operation with `cutonaut catalog picture visual.blur --schema --example --check --json`. The version filters the shipped CEP schema. `--check` reports missing local FFmpeg filters. Insert `example` at the reported `location` in a full plan, bind registered IDs and validate the plan.

Вызовите `cutonaut catalog`, затем `cutonaut catalog picture --protocol 1.2`. Запросите одну операцию через `cutonaut catalog picture visual.blur --schema --example --check --json`. Версия фильтрует поставляемую схему CEP. `--check` сообщает об отсутствующих локальных фильтрах FFmpeg. Вставьте `example` в полное описание плана по адресу `location`, подставьте зарегистрированные ID и провалидируйте план.

### Local narration / Локальная озвучка

Commands, parameters, models and licenses are listed in the [TTS guide](TTS.md).

Команды, параметры, модели и лицензии перечислены в [руководстве TTS](TTS.md).

### Benchmarks / Бенчмарки

`benchmark run NEW_DIR` measures a fresh synthetic workflow. `benchmark compare` compares the reports. See [benchmark commands and the human review rubric](BENCHMARKS.md).

`benchmark run NEW_DIR` измеряет синтетический сценарий в новом каталоге. Для сравнения отчётов используйте `benchmark compare`. См. [команды и методику человеческой проверки](BENCHMARKS.md).
