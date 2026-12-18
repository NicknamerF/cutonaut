# Cutonaut Edit Protocol (CEP)

Контракт поставляется в [JSON Schema Draft 2020-12](../cutonaut/schemas/edit-plan.schema.json). `export --protocol VERSION` добавляет компактную схему выбранной версии к данным проекта. Схемы manifest, capabilities, evidence request, evidence response, event card и render report находятся рядом. Каталог `Cutonaut_JSON_Functions.md` описывает целевой формат, фактическое подмножество перечислено в [статусе реализации](../IMPLEMENTATION_STATUS.md) и `capabilities`.

## Совместимость после переименования

CEP сохраняет форматы 1.0, 1.1 и 1.2 и их семантику. Cutonaut открывает проекты CrabCut, читает их анализы и планы и использует существующий кеш. Оставляйте сохранённые `project_id`, `analysis_id`, идентификаторы ресурсов и планы без правок. Переименование меняет заголовки и `$id` новых JSON Schema, которые теперь используют `cutonaut.local`. Ранее экспортированные схемы содержат собственные правила валидации.

Cutonaut захватывает системные блокировки сначала на `.crabcut.lock`, затем на `.cutonaut.lock`. Первый файл обеспечивает взаимное исключение с прежними версиями, в том числе для новых проектов. Оба файла остаются на диске после завершения команды. Блокировки освобождает ОС при закрытии файлов или завершении процесса. Не удаляйте и не переименовывайте эти файлы, пока проект используется. Из прежних переменных окружения Cutonaut читает `CRABCUT_ASR_MODEL` и `CRABCUT_CUDA_DLL_DIRS`, когда соответствующие `CUTONAUT_ASR_MODEL` и `CUTONAUT_CUDA_DLL_DIRS` отсутствуют.

Сохранённые проекты, титры и экспорты могут содержать прежнее название как часть пользовательских данных. Новый демонстрационный проект создаётся отдельно в `cutonaut-demo/`.

## Шкалы времени и версии

Все времена во входных командах целые миллисекунды. Интервалы полуоткрытые. SOURCE начинается у приведённого начала контейнера, ELEMENT начинается вместе с клипом или элементом, OUTPUT начинается вместе с результатом, SEQ начинается вместе с вложенной сценой. План привязан к ID проекта и анализа. Ресурсы передаются как зарегистрированные ID и проверяются по SHA-256. Внешние команды, URL, пути и вычисляемые строки отсутствуют в исполнительных объектах.

- **1.0** использует последовательный `timeline`. Скорость влияет на картинку и звук. Дополнительный локальный звук можно разместить через `audio_bed`. Кроссфейд занимает часть обоих клипов и уменьшает итоговую длительность.
- **1.1** также принимает `composition`. Элементы размещаются по OUTPUT. Аудио задаётся отдельными дорожками, включая J/L-cut и музыку. Перекрытия визуальных элементов разрешены на разных дорожках. На дорожке последовательного формата разрешён кроссфейд.
- **1.2** дополняет 1.1 вложенными сценами с отдельными экземплярами изображения и аудио, обработкой нижнего композита, LUT и экспозицией, статическими и анимированными уровнями шин и дорожек, явным хвостом звука, главами, SRT/VTT, кадрами и WAV-стемами до мастеринга. Предыдущие версии загружаются в то же внутреннее представление.

Движок рассчитывает границы от общего нуля на рациональной кадровой и семпловой сетках. Начальная и конечная границы переходят на ближайшую метку сетки, которая лежит в той же точке или позднее. Итоговый MP4 использует CFR, H.264, AAC, SDR и чёрный фон по умолчанию, масштабирование выполняется в FFmpeg. Сопоставление SOURCE на кадровой сетке зависит от декодированных PTS и политики `fps` FFmpeg. Для замедленного видео используются существующие кадры. Обратное воспроизведение ограничено короткими фрагментами и бюджетом декодированных кадров.

Поддерживаются `linear`, `step`, `ease_in`, `ease_out`, `ease_in_out`. Первый keyframe стоит в нуле, последний держится до конца. В 1.1 визуальные кривые доступны для opacity, позиции и вращения. Статические transform также настраивают размеры, масштаб, anchor и отражения. Маски прямоугольника и эллипса действуют в пространстве элемента, без feather. В 1.2 цветокоррекция adjustment применяется к нижнему композиту и смешивается по opacity. LUT использует 3D Cube с сеткой 2–33 и RGB-доменом 0–1, интерполяция тетраэдральная. Экспозиция использует фильтр FFmpeg exposure. Поддерживаемые параметры и локальные границы перечислены непосредственно в схеме.

Вложенные сцены используют частоты корневой композиции. Картинка и звук вставляются раздельно через `sequence_video` и `sequence_audio`. В этой сборке такое вхождение использует один сегмент `rate=1`. Прозрачные холсты поддерживаются для обычных слоёв. Adjustment требует непрозрачный локальный холст. Глубина вложенности ограничена тремя уровнями, циклы отклоняются при компиляции.

Аудио микшируется блоками во float. Ducking измеряет RMS по 50 мс. Для стереопанорамы применяется ослабление противоположной стороны. Переходы имеют линейную или equal-power огибающую. Пограничные anti-click ramps и сглаживание ступеней аудио занимают до 5 мс. Анализ использует моно 16 кГц, окна RMS и sample peak 250 мс, эвристику тишины ниже −50 dBFS и детектор сцен FFmpeg с частотой 4 кадра/с. Контактный лист включает индекс запрошенных моментов и фактических PTS декодированных кадров.

Мастер измеряет громкость EBU R128 и true peak по всему миксу, применяет ограниченный gain и опциональный лимитер с передискретизацией 192 кГц, затем повторяет измерение декодированного AAC. При конфликте целевой громкости и ограничения пиков приоритет у пиков. Report содержит фактические показатели и предупреждение при отклонении от цели.

## Графемы в тексте

Границы spans, подсветки и анимированного раскрытия определяются по Unicode 16.0.0, [UAX #29, редакция 45](https://www.unicode.org/reports/tr29/tr29-45.html). Смещения CEP остаются индексами кодовых точек исходной строки. Дорелизная реализация использовала Unicode 18.0, поэтому у некоторых строк границы изменились. Пример и точные правила приведены в [§24.2 спецификации](../Cutonaut_SPEC.md#242-элементы-и-текстовые-параметры).

В запросе `evidence_request` можно опустить `analysis_id` для исследования зарегистрированного источника до глобального анализа. В этом случае поле также отсутствует в `evidence_response`. Действуют те же SOURCE-координаты и ограничения доступа к медиа. Тип `frame` возвращает первый декодированный кадр внутри полуоткрытого диапазона. Манифесты анализа и edit plan по-прежнему используют `analysis_id`.

Поле `detail` в запросах evidence допускает `"local"` и `"exact"`. Обычные запросы с `"exact"` используют источник напрямую. С `analysis_id` точный запрос допускает только элементы `transcript_comparison`, `audio_events`, `visual_metrics` и `adaptive_contact_sheet`. Ответ сохраняет выбранную детализацию. Кандидаты в визуальные изменения содержат PTS в SOURCE, тихие интервалы опираются на оконный RMS. Глобальный индекс `overview_file` экспортируется рядом с манифестом и оставляет формат edit plan прежним.

Adaptive ASR evidence uses `transcript_comparison` with a baseline `analysis_id` and an explicitly selected local alternative model. It publishes both readings in an immutable evidence bundle. All coordinates refer to SOURCE. The [CLI reference](CLI.md#adaptive-asr) describes limits and advisory scores.

`audio_events` measures the requested stream directly. An optional baseline ID adds ASR review cues where available. Rows name their detector and carry a half-open SOURCE interval or a point timestamp. See the [audio-event thresholds](CLI.md#audio-event-evidence).

`visual_metrics` publishes sampled luma data, detector runs and representative SOURCE positions. `adaptive_contact_sheet` uses that evidence to publish selected frames with a timestamped index. See the [visual activity CLI](CLI.md#visual-activity-evidence) for parameters and sampling limits.

The optional `event_card` document has a SOURCE interval, title, references to evidence by request/item ID, agent-authored annotations, and links to other cards with qualitative uncertainty. Evidence results remain in their original bundles. Cards do not change Edit Plan semantics. See [Event cards](CLI.md#event-cards).

CEP 1.2 clip timelines support optional `stream_gains` for distinct selected streams, applied before the existing averaged mix. Optional `master_audio.peak_strategy` defaults to `preserve` and accepts `limit` with `two_pass` and the limiter enabled. The selected strategy is verified against decoded AAC.

Клиповый CEP 1.2 поддерживает необязательное `stream_gains` для отдельных выбранных потоков до штатного усреднения. Необязательное `master_audio.peak_strategy` по умолчанию равно `preserve` и допускает `limit` при `two_pass` и включённом лимитере. Выбранный режим проверяется на декодированном AAC.

## Installed operation reference / Справочник установленной сборки

Use `cutonaut catalog`, then `cutonaut catalog picture --protocol 1.2`. Request one operation with `cutonaut catalog picture visual.blur --schema --example --check --json`. The version filters the shipped CEP schema. `--check` reports missing local FFmpeg filters. Insert `example` at the reported `location` in a full plan, bind registered IDs and validate the plan. In a location, `[]` marks an array element and `@tag` selects a branch. CEP syntax, local filter inventory and semantic validation are separate checks. Full runnable plan templates are available under `examples`.

Вызовите `cutonaut catalog`, затем `cutonaut catalog picture --protocol 1.2`. Запросите одну операцию через `cutonaut catalog picture visual.blur --schema --example --check --json`. Версия фильтрует поставляемую схему CEP. `--check` сообщает об отсутствующих локальных фильтрах FFmpeg. Вставьте `example` в полное описание плана по адресу `location`, подставьте зарегистрированные ID и провалидируйте план. В адресе `[]` обозначает элемент массива, `@tag` выбирает ветку. Синтаксис CEP, наличие локальных фильтров и семантическая проверка проверяются отдельно. Полные шаблоны монтажных планов доступны через `examples`.

Filter availability / Наличие фильтров. Local capabilities list exposure and LUT only when FFmpeg offers `exposure` and `lut3d` respectively. Peak limiting requires both `alimiter` and `loudnorm`. `validate` checks these conditions on the installed FFmpeg.

Локальные capabilities объявляют экспозицию и LUT при наличии `exposure` и `lut3d` соответственно. Ограничение пиков требует `alimiter` и `loudnorm`. Команда `validate` проверяет эти условия на установленном FFmpeg.
