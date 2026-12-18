# Technical benchmarks / Технические бенчмарки

```text
cutonaut benchmark run RUN_CPU --encoder cpu --trials 3 --json
cutonaut benchmark run RUN_NVENC --encoder nvenc --trials 3 --json
cutonaut benchmark compare RUN_CPU/benchmark.json RUN_NVENC/benchmark.json --backends --json
```

Use a new directory for each run. Each trial starts from an empty project and recreates the same analysis/evidence workload. Cold means empty relevant Cutonaut cache, with the operating-system page cache left to the host. Repeat steps reuse the same project and differ in evidence request IDs or output filenames. Preview and mix can share caches with subsequent stages. Compare first preview, mix and final render at the same stage in both runs. Per-stage counters show which work was reused. Run serially on an idle machine with matching power and driver settings.

Используйте новый каталог для каждого прогона. Каждый повтор начинается с пустого проекта и выполняет тот же набор анализа и evidence. Холодный прогон означает пустой соответствующий кэш Cutonaut. Файловым кэшем управляет ОС. Повторные запросы используют тот же проект, новый ID evidence или новое имя результата. Предпросмотр и сведение могут прогреть кэш для следующих этапов. Сравнивайте первые предпросмотр, сведение и полный рендер на одинаковых этапах. Счётчики показывают повторно использованные вычисления. Выполняйте прогоны последовательно на свободной машине при одинаковых настройках питания и драйверов.

The report records end-to-end subprocess wall time, process-level `--profile` stages and actual backends, cache counters, raw stdout/stderr byte lengths, and artifact file sizes. The full and compact capabilities calls illustrate response size changes. Results include decoded SOURCE frame PTS against a known 20 fps grid and OUTPUT cut positions against the sample/frame oracle. A synthetic positive and negative case exercise missing setup, black frames, audio discontinuity, silence and reuse. Inspect per-check fields. The warning oracle uses only listed synthetic cases.

Отчёт сохраняет полное время дочернего CLI, этапы `--profile` и фактические бэкенды, счётчики кэша, длины stdout/stderr в байтах и размеры артефактов. Полный и компактный запросы capabilities показывают разницу в объёме ответа. Декодированные PTS SOURCE сравниваются с известной сеткой 20 fps, склейки OUTPUT — с эталонной сеткой кадров и семплов. Положительный и отрицательный синтетические сценарии проверяют потерю подводки, чёрные кадры, скачок звука, тишину и повторное использование. Смотрите поля каждой проверки. Эталон предупреждений ограничен перечисленными синтетическими случаями.

NVENC selects hardware encoding. Composition or decoding may still execute on CPU. Add prepared local Faster Whisper weights and a locally synthesized speech WAV to measure ASR. Compare CPU and CUDA explicitly with the same model and speech fixture. CLI byte counts depend in part on local path lengths and serialization. Peak RSS belongs to the reported process, and CUDA worker memory is an available snapshot. Windows GPU accounting may omit memory measurements.

NVENC включает аппаратное кодирование. Композитинг или декодирование могут выполняться на CPU. Для замеров ASR укажите подготовленные веса Faster Whisper и локально синтезированный WAV. Сравнивайте CPU и CUDA с одинаковыми весами и речевой фикстурой. Объём CLI в байтах частично зависит от длины локальных путей и сериализации. Пиковый RSS относится к указанному процессу. Память CUDA-воркера отражает доступный снимок, а в Windows такой замер может отсутствовать.

```text
cutonaut benchmark run ASR_CPU --model MODEL_DIR --speech SYNTHETIC.wav --device cpu --language en --json
cutonaut benchmark run ASR_CUDA --model MODEL_DIR --speech SYNTHETIC.wav --device cuda --language en --json
cutonaut benchmark compare ASR_CPU/benchmark.json ASR_CUDA/benchmark.json --backends --json
```

## Versions and local field runs / Версии и локальные полевые прогоны

Run both versions through the same benchmark harness. Pass an interpreter with the other Cutonaut version installed via `--engine-python`. Specify `--label` to record the corresponding Git revision when versions share a package number. The report also fingerprints the target's Python sources. The target needs the profiled editing and review CLI introduced by the performance work. The comparator checks suite version, host/FFmpeg fingerprint, settings and input hashes. Use `--backends` for deliberate backend comparisons. Byte deltas depend on serialization and paths, and elapsed-time deltas depend on host load.

Запускайте обе версии через одну версию бенчмарка. Укажите интерпретатор с другой установленной версией Cutonaut через `--engine-python`. Если номера пакетов совпадают, сохраните Git-ревизию в `--label`. Отчёт также содержит хеш Python-исходников измеряемой версии. Целевая сборка должна поддерживать профиль команд монтажа и проверки, добавленный в работе над производительностью. Сравнение проверяет версию набора, параметры, отпечаток машины и FFmpeg, а также хеши входов. Для намеренного сравнения бэкендов используйте `--backends`. На разницу объёмов влияют сериализация и пути, на разницу времени — нагрузка машины.

```text
cutonaut benchmark run BASELINE --engine-python BASELINE_PYTHON --label REV_A --trials 3 --json
cutonaut benchmark run CANDIDATE --label REV_B --trials 3 --json
cutonaut benchmark compare BASELINE/benchmark.json CANDIDATE/benchmark.json --json
cutonaut benchmark run PRIVATE_RUN --source LOCAL_VIDEO --field-start-ms 12000 --json
```

Keep personal recordings, derived exports and reports under a private local directory. Field mode registers the original in place and checks its byte hash. It measures global analysis of the file and uses the selected 3.4-second window with video and audio for local evidence, cuts and render. Pick the interval by reviewing the source first. A local `--model` optionally runs ASR on the selected video. File reports contain timing, size and diagnostic aggregates. The working directories also contain local media, review details and transcripts. Keep those directories private. Field mode records timestamp delays and warnings for inspection, with no synthetic ground truth.

Храните личные записи, производные выгрузки и отчёты в закрытом локальном каталоге. Полевой режим регистрирует файл на месте и проверяет его хеш. Глобальный анализ охватывает исходник, локальные evidence, склейки и рендер используют выбранное окно в 3,4 секунды с видео и звуком. Выберите его после просмотра исходника. С локальным `--model` можно запустить ASR по видео. Отчёт содержит численные замеры и сводку предупреждений, а рабочие каталоги также содержат локальное медиа, детали проверок и расшифровки. Храните эти каталоги закрытыми. Полевой режим сохраняет смещения таймингов и предупреждения для ручного просмотра, без синтетической разметки.

## Human review / Человеческая проверка

Give reviewers the brief, target audience and intended duration. Use two or more variants from the same material. Rename them to neutral IDs, randomize presentation order independently, and match the screen, playback volume and encoding. Ask reviewers to watch without seeing the plan or warnings. First record a one-sentence account of who did what, why it mattered and how it resolved. Then rate the following dimensions independently from 1 to 5 and cite OUTPUT times:

| Dimension | 1 | 3 | 5 |
|---|---|---|---|
| Context | A key cause or outcome is lost | Main event follows with some inference | Setup, action and consequence read naturally |
| Pace | Important beats are rushed or stalled | Some pauses or trims distract | Enough time to orient, anticipate and react |
| Audio balance | Speech or essential cues are masked | Mostly clear with some distraction | Speech, ambience and accents remain intelligible |
| Editorial choices | Techniques obscure the event | Choices are serviceable | Timing, framing and effects clarify the intended beat |

Дайте проверяющим бриф, аудиторию и целевую длительность. Возьмите хотя бы два варианта из одного материала. Переименуйте их нейтрально, перемешайте порядок показа отдельно для каждого зрителя и уравняйте экран, громкость и параметры кодирования. Показывайте без плана и технических предупреждений. Сначала попросите пересказать одним предложением, кто что сделал, почему это важно и чем кончилось. Затем попросите поставить независимую оценку от 1 до 5 по каждому критерию и привести примеры с таймингами OUTPUT:

| Критерий | 1 | 3 | 5 |
|---|---|---|---|
| Контекст | Потеряна ключевая причина или развязка | Основное событие понятно с догадками | Подводка, действие и последствие ясны |
| Темп | Важные моменты скомканы или затянуты | Несколько пауз или склеек отвлекают | Есть время сориентироваться, предвосхитить и увидеть реакцию |
| Аудиобаланс | Речь или важные звуки замаскированы | В основном разборчиво, местами мешает фон | Речь, фон и акценты различимы |
| Монтажные решения | Приёмы заслоняют событие | Решения в целом уместны | Тайминг, композиция кадра и эффекты проясняют событие |

Report reviewer count, independent scores per dimension, recurring timecoded comments and disagreements. Recheck named SOURCE context after the first viewing. Keep artistic judgments in the review sheet and technical metrics in the benchmark report. Treat response sizes as bytes. Token counts require an identified tokenizer and serialization.

Запишите число проверяющих, отдельные оценки по критериям, повторяющиеся комментарии с таймингами и разногласия. После первого просмотра проверьте названный контекст на шкале SOURCE. Художественные суждения оставляйте в листе рецензирования, технические показатели — в отчёте бенчмарка. Объём ответа указывается в байтах. Для подсчёта токенов нужны конкретный токенизатор и формат сериализации.
