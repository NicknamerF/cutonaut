# Статус Cutonaut 0.1.0

Cutonaut работает как локальное Windows CLI. Доступны режим прямого агента и обмен готовыми файлами. Cutonaut Edit Protocol (CEP) 1.0, 1.1 и 1.2 компилируется в одну модель таймлайна. Поддерживаемое подмножество зависит от версии плана и локальной сборки FFmpeg.

Дистрибутив, Python-пакет и CLI теперь называются `cutonaut`. Ранее созданные проекты, анализы и планы открываются напрямую. Версия формата реестра сохранена. Расширение видеорендера использует новый ключ видеокеша. Общий файл блокировки и резервные имена переменных описаны в [разделе совместимости CEP](docs/PROTOCOL.md#совместимость-после-переименования).

## Реализовано

| Область | Текущее поведение |
|---|---|
| Проект и агент | Неинтерактивные команды, JSON stdout и диагностический stderr, автоматический проект и импорт через `analyze --input`, реестр локальных медиа с SHA-256, проверка источников до публикации, блокировка проекта |
| Анализ | Faster Whisper с CUDA или CPU, время сегментов и слов, VAD, контекстное перекрытие блоков, атомарные чекпоинты, признаки тишины, RMS и sample peak по 250 мс, сцены по выборке кадров FFmpeg |
| Обмен | Схемы шести документов Draft 2020-12, текстовый manifest и обзор, краткая схема выбранной версии, выборочные слова, метрики, события, контактные листы и короткие фрагменты |
| 1.0 | Резы, перестановка, ретайм с сохранением тона, цвет, crop, zoom, fade, размытие прямоугольника, caption и image overlay, локальная музыка, gain/mute/огибающие, EQ, лёгкое шумоподавление и компрессия, кроссфейд |
| 1.1 | Независимые слои и дорожки, J/L-cut, video/image/solid/text, tone, freeze/reverse/ramp для видео, crossfade/wipe/slide/push, режимы RGB, анимируемые rect/ellipse и feather, ключи геометрии, цвета, blur и текста, spans и подсветка, статический flip, независимые музыка и SFX, шины с ducking, delay/reverb и pitch shift через FFmpeg rubberband |
| 1.2 | Вложенные сцены с отдельными экземплярами видео и аудио, прозрачные вложенные холсты, adjustment цвета нижнего композита, exposure, Cube LUT, статический corner pin, directional blur, счётчик, автоматизация gain на треках и шинах, звуковые хвосты, главы, SRT/VTT, кадры и WAV-стемы до мастеринга |
| Мастер и рендер | Предпросмотр диапазона и обычный рендер через одну модель, рабочая проба NVENC и libx264, потоковый блочный микс, два измерения LUFS/dBTP с ограничением усиления и пиков, временные файлы и кеш, отчёт с фактическим профилем и длительностью |

## Ограничения

- Подмножество 1.0 пока не включает speech-aided leveling. Метрики анализа используют выбранные дорожки после преобразования в моно 16 кГц. Полное профилирование исходных дорожек по LUFS, LRA, dBTP, waveform и beat markers остаётся отдельной задачей.
- Обзор делится по времени и объёму текста. Контактный лист содержит индекс запрошенных моментов и фактических PTS декодированных кадров. ASR-таймкоды остаются оценочными, результат дедупликации на границе чанков зависит от распознавания. Редактируемые транскрипты, автосборка субтитров из ASR и отдельные исходные прокси пока отсутствуют.
- В CEP 1.1 доступны ключи `transform.scale_x/scale_y/width_rel/height_rel`, `crop.x/y/w/h`, числовых параметров `color` и `blur`, а также `masks.<mask_id>.x/y/w/h/feather_rel`. В 1.2 добавляются ключи `exposure.ev`, `lut3d.mix` и `directional_blur.angle_deg/length_rel` по пути `effects.<effect_id>.<parameter>`. Для прямоугольников проверяются границы в ключах, в левых пределах ступенек и в экстремумах интерполяции между ключами.
- Анимированные оси scale меняют размер после fit. Статический scale сохраняет размер области fit прежних планов. Маски rect/ellipse в пространстве элемента ограничивают его альфу, а маски холста применяются после размещения. Пересечение масок умножает альфу. Статические жёсткие маски элемента сохраняют прежний порядок при flip. Feather — линейный переход вокруг границы в долях короткой стороны. У эллипса ширина перехода приближается через меньшую полуось. Маска эффекта смешивает обработанные цвета с исходными, сохраняя альфу элемента.
- Wipe заменяет часть кадра по направлению движения границы. Slide сдвигает входящий кадр поверх исходящего. Push сдвигает оба кадра; позиции slide и push округляются по чётным пикселям 4:2:0. В перекрытии пары используется blend mode входящего элемента. Multiply, screen, add и overlay вычисляются в 8-битном нелинейном SDR RGB, затем применяется source-over с альфой. Независимые аудиодорожки сохраняют собственные интервалы и автоматизацию.
- Gaussian blur использует `radius_rel` как sigma в долях короткой стороны холста. Directional blur в 1.2 использует девять равновесных билинейных отсчётов вдоль центрированного отрезка с прижатием к краю холста. Оба фильтра обрабатывают цвет при неизменной альфе. Отсчёты могут брать цвет из прозрачных областей рядом с краем элемента.
- Типографические spans задают цвет, относительный размер и жирность. Подсветка использует цвет последнего активного диапазона из массива. Смещения считаются в кодовых точках Unicode. Границы проверяются по расширенным графемным кластерам Unicode 16.0.0 (UAX #29, редакция 45). Счётчик 1.2 поддерживает 0–3 десятичных знака, группировку неразрывным пробелом и округление половин от нуля. Для стилизованного текста нужен локальный шрифт с нужными глифами. Жирные spans требуют его жирного начертания. Смешанные направленности текста через границы spans и переносы по правилам отдельных языков отдельно не проверены.
- Новые динамические параметры вычисляются на глобальной кадровой сетке; рендерер строит FFmpeg-графы блоками до восьми кадров для активных кривых этих параметров. На длинных анимированных сценах это дороже потоковых фильтров. Замеры 4K для этого режима не проводились.
- Для аудио предусмотрены положительные постоянные скорости на отдельных сегментах. Вложенные элементы работают с одним сегментом rate=1. Adjustment работает на непрозрачном локальном холсте. Corner pin поддерживает статические выпуклые четырёхугольники. Хвост delay/reverb использует ограниченные линии задержки.
- HDR tone mapping, цветовые scopes, planar tracking, анимированный corner pin, polygon/matte, optical flow, smooth cut, стабилизация, диаризация, ротоскопинг, source separation и multicam drift не реализованы. Возможности каталога, которых нет в схеме текущей сборки, отклоняются явной диагностикой.
- Кеш ускоряет повторный рендер и удерживает производные файлы в проекте. Сжатые видеофрагменты и PCM обрезаются до суммарного бюджета после успешного рендера. Отменённые и неуспешные задания сохраняют завершённые блоки. Потребление RAM и VRAM на полноразмерной пользовательской записи ещё не проверено.

## Проверки в рабочем окружении

- После перехода на uniseg 0.10.1 проверены все 1 093 случая официального GraphemeBreakTest Unicode 16.0.0. Дополнительные проверки охватывают границы стилей и подсветки для составных эмодзи, флагов, диакритики, кириллицы, деванагари и бенгальского письма. Декодированные кадры подтверждают раскрытие кириллицы с комбинируемым знаком, включение и выключение подсветки и работу счётчика. После удаления regex из тестового окружения `pip check` прошёл, а `python -m pytest -q` дал 28 прошедших тестов и один пропуск опционального ASR. Pytest предупредил о записи кеша.
- Расширение проверено командой `python -m pytest -q` в Windows с FFmpeg 7.1 и Python 3.11. За 74,37 с прошли 20 тестов. Один опциональный тест Faster Whisper пропущен, поскольку не заданы локальный речевой образец и веса модели. Pytest выдал предупреждение о записи `.pytest_cache`. Демонстрация `examples/demo.py` создала проект с нуля и отрендерила `keyframe_demo` на CPU, 60 кадров при 24 кадрах/с. Отдельная схема обмена CEP 1.2 проверена на `examples/keyframes.json`.
- Декодированные кадры CEP 1.1/1.2 проверяют ступеньку punch-in, промежуточный масштаб и возврат, смещение и изменение размеров crop, тряску со scale и вращением, нарастание Gaussian blur, направление directional blur, движущуюся прямоугольную маску, изменение её размеров и полупрозрачную границу. Проверяются кадры wipe, slide и push, независимость верхней дорожки, значения RGB четырёх blend modes, графемный reveal и цвет активного слова. Кадры числового счётчика сравнены с растром ожидаемых строк `N -2.0`, `N 20.0`, `N 42.0`. Проверки компиляции отклоняют выход анимированного прямоугольника за границу между ключами, неизвестный ID эффекта и span внутри графемы.

- Windows и Python 3.11.9, FFmpeg/FFprobe 7.1, RTX 4060 8 ГБ. Чистая установка в `.venv` прошла. Проверено кодирование через libx264 и NVENC, включая открытие выведенного MP4.
- После переименования Cutonaut установлен из wheel в новую среду Python 3.11. Команда `cutonaut doctor --json` выполнена вне исходной папки. Все 16 тестов прошли, включая CUDA ASR. Сквозные тесты проверяют декодированные цвета и уровни, целевые LUFS и true peak, временное размещение, VFR с ненулевыми PTS и поздней аудиодорожкой, кириллицу, отклонённые операции, кеш и ревизии.
- В шести JSON Schema поменялись только заголовки и `$id`. По контрольным суммам подтверждена сохранность 115 файлов ранее созданных проектов. На копии демонстрационного проекта сохранился `analysis_id`, анализ не потребовал обработки чанков, а повторный рендер использовал все 5 видеофрагментов и 2 аудиофрагмента из прежнего кеша.
- Длинный синтетический вход длился 03:30:00.064 по метаданным. Формат 320×320, 1 кадр/с, синусоидальный звук, ASR отключён. Профилированный прогон обработал 43 блока за 16.407 с. На RTX с NVENC получился MP4 00:15:00.000 за 172.016 с, включая 159.625 с на мастеринг и проверку. Кеш составил 337.88 МиБ. Общее использование памяти RTX по `nvidia-smi` выросло с 1411 до наблюдаемого пика 1697 МиБ. Этот профиль проверяет длинный вход, выборку с конца, монтажный хронометраж и публикацию результата. Полноразмерная запись посиделок и её транскрипция здесь не использовались.
- На 11-секундном публичном речевом образце прошли Faster Whisper Tiny на CPU с `int8` и на RTX 4060 с `int8_float16`. Контроль проверил время слов в SOURCE, повторное использование чекпоинтов и рендер новой ревизии без повторного ASR. CUDA работает в отдельном процессе. Проверено переключение на CPU при ошибке загрузки нативных библиотек.

## Публикация результатов в Windows

- На Windows с Python 3.14.2 воспроизведено отсутствие наследуемой записи чтения для встроенной группы Users после переноса файла из `.cutonaut-*` через `Path.replace`. Файл, созданный в каталоге назначения напрямую, получил эту запись. На перенесённом файле её восстановил `icacls /inheritance:e`. На Python 3.11.9 тот же минимальный сценарий с обычной наследуемой записью воспроизвести не удалось.
- На Windows с FFmpeg 7.1 два новых теста проверяют итоговый MP4, предпросмотр, WAV-стем, PNG, главы, отчёты, M4A и манифест evidence. ACL сравниваются с ACL объектов, созданных непосредственно в соответствующем каталоге. Проверены общая папка и папка без записи для группы Users, декодирование кадров и M4A, сохранность существующей цели при ошибке замены, удаление временных файлов и код `OUTPUT_PUBLICATION` в JSON CLI и отчёте. Оба теста прошли на Python 3.14.2 и 3.11.9.
- Полный `python -m pytest -q` на Python 3.11.9 дал 31 успешный тест, 2 успешных подтеста и 1 пропуск опционального Faster Whisper за 79,66 с. Pytest предупредил об отказе в записи своего кэша.
- Субтитры используют тот же путь публикации, отдельной проверки их ACL не было. ACL исходного полевого файла, открытие в VLC под отдельной учётной записью и прогон на других ОС не проверялись. На Windows временные файлы рендера получают права каталога ещё до переименования. Атомарность сохраняется для каждого файла рендера и для каталога evidence целиком.

## Работа внешнего агента через установленный CLI

- Wheel включает руководство, шесть схем CEP и три шаблона. Команды `guide`, `schema` и `examples` доступны до создания проекта. Профиль `capabilities`, регистрация ID, создание проекта и анализ используют существующие механизмы. Семантика CEP не менялась.
- На Windows в чистом venv Python 3.11 проверен установленный `cutonaut.exe` из отдельной временной папки с пробелами в пути, с очищенным `PYTHONPATH` и без путей репозитория в PATH. Для сценария использовались установленный CLI, встроенные руководство, схемы и примеры, PowerShell для подстановки ID, FFmpeg для синтетического источника и проверки. Проверены discovery, создание проекта и регистрация, анализ без ASR, экспорт, валидация и рендер CEP 1.1. Отчёт вернул `success`, 3417 мс. Декодированы синий и красный кадры в ожидаемом порядке, SHA-256 исходника совпал. Доступ к репозиторию на уровне разрешений ОС отдельно не блокировался.
- `python -m pytest -q`: 29 прошли, 1 опциональный тест Faster Whisper пропущен, 1 предупреждение о правах на кэш pytest (84,66 с). Тест ресурсов CLI проверяет варианты схем, примеры и ошибку аргументов вне проекта. В отдельной проверке wheel использовано обращение к CLI без реального сеанса Codex. Подключение Skill к запущенному Codex и ASR в чистом venv не проверялись.

## Аудит переименования

- В исходниках исключения используют имя `CutonautError`. Прежние имена переменных окружения сохранены как резервные. CLI, метаданные сборки и схемы используют Cutonaut.
- Cutonaut удерживает обе системные блокировки, включая прежнюю `.crabcut.lock`, чтобы новые и старые установки могли безопасно работать с одним проектом. Тест проверяет захват обоих файлов из отдельного процесса во время операции и после неё, а также запрет публикации поверх обоих файлов. Проверено в Windows. Игнорируемые локальные демонстрационные проекты и прежняя копия сборки в `build/` остаются в рабочей папке.
- `python -m pytest -q` из `.venv` за 80,04 с дал 32 прошедших теста, 2 прошедших подтеста и 1 пропуск опционального Faster Whisper. Pytest предупредил об отказе в записи кеша.

## Компактные ответы CLI

- Для рабочих команд по умолчанию отправляется сводка. `--json --full` восстанавливает прежний подробный ответ. Форматы CEP, схемы и содержимое экспортируемых пакетов сохраняются. Новая запись на диске при `validate` в компактном режиме ограничивается картой таймлайна в `cache/validation/`.
- Измерение выполнено по сырым байтам stdout в Windows из `.venv` на синтетическом плане из 28 последовательных фрагментов с видео и звуком (56 строк карты таймлайна). Базовый формат воспроизводит `--json --full`. `validate`: 38 750 байт и 1 483 строки → 409 байт и 1 строка (−98,94% байт). `compile`: 38 892 байта и 1 484 строки → 344 байта и 1 строка (−99,12% байт). Длина абсолютного пути влияет на число байт.
- Регрессии проверяют совпадение сохранённой карты с полным ответом, отсутствие сохранённой ревизии после validate, выбор полей, страницы, пути к манифестам и отчётам, отказ элемента evidence и путь к отчёту при ошибке рендера. `inspect` читает весь JSON до разбиения на страницы. Для кеша validation нет автоматической очистки. Диагностика сохраняется целиком, поэтому объём сводки зависит от числа предупреждений.
- `python -m pytest -q`: 33 теста и 2 подтеста прошли, 1 опциональный тест Faster Whisper пропущен за 88,04 с. Pytest предупредил об отказе в записи кеша.

## Проверка установки wheel на Windows

- Свежий wheel собран через `pip wheel --no-deps`. Проверены установка с зависимостями в чистый Python 3.11 venv, `pip check` и запуск `Scripts/cutonaut.exe` по полному пути.
- Отдельно проверена установка `--user` с временным `PYTHONUSERBASE` и вызовом `py -3.11 -m cutonaut`. Обе проверки выполнялись во временной рабочей папке вне репозитория, без PYTHONPATH и без Scripts в PATH.
- Через обе точки входа проверены версия, guide, capabilities, все шесть схем, три примера, пути установки и FFmpeg/FFprobe в doctor, вывод skill, установка и замена его файла. Локальный Codex app-server вернул активный Cutonaut в `skills/list` для временной папки с `.agents/skills`. Вызов навыка моделью и установка в домашний каталог не проверялись.
- `.venv/Scripts/python -m pytest -q`: 33 passed, 1 skipped, 2 subtests passed. Пропущен тест ASR с синтетической речью, требующий явных путей к аудио и модели. Pytest выдал одно предупреждение о правах на запись кеша.

## Проверка готовности GPU и восстановления ASR

- Windows, Python 3.11, RTX 4060 8188 MiB, драйвер 610.88 и FFmpeg 7.1. `doctor` отдельно подтвердил обнаружение карты, кодирование через NVENC и инференс Faster Whisper tiny через CTranslate2 CUDA с `int8_float16`.
- В изолированном окружении оставлены локальные cuDNN и NVRTC, исключена cuBLAS. `doctor` показал сохранённую доступность NVENC и отсутствие cuBLAS. Строгий CUDA ASR завершился с кодом 3 и именем DLL. Разрешённый fallback выполнил анализ синтетической речи на CPU с `int8`.
- После подключения локальной cuBLAS проверка и анализ той же речи прошли на CUDA. Компактный ответ и манифест указали фактический бэкенд. GPU-анализ пересчитал CPU-транскрипт и на следующем запуске переиспользовал GPU-чекпоинт. Рендер с запретом CPU fallback записал `h264_nvenc` в отчёт. Из MP4 декодированы тестовый кадр и звуковая дорожка.
- `.venv/Scripts/python -m pytest -q` с локальными весами tiny и синтетической английской речью на CUDA: 40 passed, 2 subtests passed. Кеш pytest направлен в доступный каталог `.deps`.
- Содержимое пересобранного wheel проверено. В него входят skill и код подготовки ASR, DLL и веса поставляются отдельно. Сетевые загрузки модели или NVIDIA wheel, другие модели, многочасовая нагрузка и платформы кроме Windows не проверялись. При сбое после успешной пробы запуск прекращается с сохранением завершённых чекпоинтов. Старые ASR-чекпоинты, записанные с ключом `auto`, остаются доступны существующим манифестам. Новый анализ выбирает ключ фактического бэкенда.

### Task 5 · preliminary audio survey

Five distributed intervals per stream, at most 25 decoded seconds per stream. RMS/peak and threshold silence use 16 kHz mono. Duplicate hints compare sampled mono PCM and can miss duplicates with altered gain, alignment or coding. Local ASR examples are optional and sampled results provide incomplete evidence. No new dependencies.

Verification on Windows/FFmpeg 7.1 with the project virtual environment. `python -m pytest -q` passed (40 passed, 1 optional ASR test skipped, 2 subtests passed). The new CLI test derives metrics from an MKV with silence and two tone streams. A separate CPU Faster Whisper tiny run on a nine-second MKV with silence and two copies of local synthetic speech found ASR text and the duplicate match on the two speech streams. Pytest reported an existing workspace cache write warning.

### Task 6 · independent analytics cache

Visual, audio, ASR, frames, local measurements and validation are independently maintained. Project-local SHA-256 keys reuse source-independent payloads. Versioned keys include the FFmpeg build, and ASR adds package versions, weight digests, language, prompt and actual device. Atomic checkpoints preserve finished work and unchanged entries on a retry. Legacy manifests remain readable. Explicit pruning can make their data unavailable until reanalysis. Cross-project sharing was evaluated and deferred to preserve project privacy, locking and retention boundaries. Auto with authorized fallback probes the backend even on a cache hit. No new dependencies.

`python -m pytest -q -o cache_dir=.deps/pytest-analytics` passed (43 passed, 2 subtests) with local tiny CPU weights and synthetic speech enabled. Tests show one new per-stream metrics computation when adding a stream with one reused track and one reused visual checkpoint, and zero processed chunks on a repeat. Mocked ASR verifies backend/model isolation and real ASR verifies unchanged checkpoint files on retry. Validation prune and a selective audio refresh were exercised through CLI.

### Task 7 · evidence from registered media

The existing evidence CLI accepts revisionless registered-source batches and supports frames, indexed sheets, audio/video excerpts with isolated streams, local word transcripts and range metrics/events. Media requires explicit permission; extraction uses source coordinates. Frame indices store measured FFmpeg PTS relative to source origin. Word timestamps remain estimates and excerpts follow codec frame/sample boundaries. Up to 20 items, 60 seconds per local non-sheet interval, 300 summed seconds of non-frame/sheet items, 120 sampled frames and 128 MiB per batch. No new dependencies.

`python -m pytest -q -o cache_dir=.deps/pytest-analytics` passed (45 passed, 2 subtests) with CPU tiny ASR and local synthetic speech enabled. Tests decode submitted JPG, AAC and MP4 artifacts, verify frame PTS and waveform, check media refusal and unknown IDs, assert unchanged source SHA-256 and no analysis manifest, and verify frame, metric and transcript cache hits on repeated requests.

### Task 8 · Semantic Zoom

Global export adds up to 24 time bins per source alongside the existing transcript and event review parts. Explicit media export adds up to 12 sparse frames per source in a separate bundle. Local evidence reuses the bounded SOURCE investigation API. Exact evidence supports up to 10 seconds per item, 60 seconds per batch, 20 ms RMS windows, an 80 ms minimum quiet span and a scene heuristic on native decoded frames. It shares the existing checkpoints, frame extraction and local model. Exact PTS is computed from the integer frame timestamp and FFmpeg filter time base. Scene-change and silence indicators are technical cues. Word boundaries are model estimates. No new dependencies.

On Windows, Python 3.11.9 and FFmpeg 7.1, `python -m pytest -q` passed (47 passed, 2 subtests) with synthetic speech and CPU Faster Whisper tiny enabled and the pytest cache under `.deps`. The new tests validate 24/12 global budgets, the visible dark-to-light cut at 1000 ms, the quiet span at 800–1300 ms, native frame positions on a dense sheet, local and exact frame-step enforcement and exact PTS 5,400,080 ms from a sparse synthetic timeline. The original field recording was not rerun. No cross-platform or real CUDA run was performed for this change.

## #9. Адаптивное распознавание речи

Обзор показывает число сегментов с флагами Whisper. `transcript_comparison` сохраняет два чтения и сходство токенов, переиспользует одну локальную модель в пакете и учитывает словарную подсказку в ключе ASR. Базовая ревизия остаётся доступна по ID. Сходство не определяет, какая версия точнее. Вероятности не калиброваны, таймкоды слов приблизительны. Новых зависимостей или весов в поставке нет.

`python -m pytest -q`: 48 passed, 2 subtests passed (118,15 с). Windows, FFmpeg, CPU Faster Whisper Tiny и локальная синтетическая речь. Новый тест с двумя подменёнными backend-моделями использует декодированное аудио FFmpeg и проверяет пакетную загрузку, флаги, выбор потока, ключ подсказки, сохранность ревизии и совпадение файлов при повторе. Качество Small и сравнение моделей на полевой записи не измерялись.

## #10. Аудиособытия для проверки

`audio_events` кэширует измерения декодированного моно выбранного потока. Доступны тихие интервалы, скачки RMS, близость отсчётов к полной шкале, смена спектрального баланса и, при наличии ревизии для потока, флаги ASR. Глобальный обзор получает счётчики из существующих окон. FFT использует окна по 250 мс и четыре полосы. Алгоритмы CPU, на интервал до 60 секунд, работают с установленными FFmpeg и NumPy. Купюры и отдельные дорожки могут изменить измерения. Детекции смеха, выкриков, перебивок, перекрытия речи, разделения фона, эмоций и диаризации нет. Качество на шумной полевой речи не измерялось. См. аудит кандидата Community-1 в [THIRD_PARTY_LICENSES.md](docs/THIRD_PARTY_LICENSES.md).

`python -m pytest -q`: 49 passed, 2 subtests passed (120,92 с). Синтетический WAV из FFmpeg проверяет паузу 0–500 мс, скачок уровня на 1500 мс, переход между полосами на 2000 мс, отсчёты около полной шкалы, счётчики overview, повторное использование кэша и exact-окна. Регрессия включает CPU Tiny на синтетической речи.

## #11. Визуальная активность

Локальные метрики и адаптивные листы используют общий независимый чекпойнт визуальных отсчётов. Опциональный глобальный проход `--visual-review` добавляет навигацию по тем же метрикам. Изменение яркости не различает движение, склейку и смену света. Детектор работает на уменьшенных кадрах, поэтому пропускает часть цветовых изменений и мелких деталей, а выборка local/global может пропустить короткие вставки. Совпадение отсчётов не гарантирует совпадения исходных кадров. OCR, визуальные эмбеддинги и генеративная модель не подключены. Новых зависимостей нет.

`python -m pytest -q`: 50 passed, 2 subtests passed (127,77 с), включая CPU Tiny с синтетической речью. FFmpeg-фикстура проверяет чёрные, белые, повторяющиеся и подвижные кадры, адаптивную выборку около склейки на 1000 мс, яркость декодированного JPG, нативные PTS при exact-запросе, глобальные счётчики и общий кэш листа и метрик.
