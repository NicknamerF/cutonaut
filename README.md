# Cutonaut

Локальный CLI для монтажа видео по JSON. Cutonaut регистрирует медиа, извлекает измерения и транскрипцию, исполняет монтажный план и проверяет готовый MP4. Пакеты анализа и планы можно передавать между Cutonaut и внешним редактором или агентом по Cutonaut Edit Protocol (CEP).

## Установка на Windows

Нужны 64-битные Python 3.11 или новее и сборка FFmpeg с `ffmpeg.exe`, `ffprobe.exe`, `libx264`, `drawtext` и `loudnorm` в PATH. Для эффекта pitch shift нужен фильтр `rubberband`. Для CUDA ASR установите совместимые библиотеки CUDA 12 (cuBLAS) и cuDNN 9, добавьте папки с DLL в PATH перед запуском. Для NVENC нужен драйвер NVIDIA с поддержкой используемой сборки FFmpeg.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -c requirements-win311.txt ".[asr,test]"
$cutonaut = ".\.venv\Scripts\cutonaut.exe"
& $cutonaut doctor --json
```

Для монтажа и измерений можно установить `.` без дополнения `asr`. Для Python новее 3.11 используйте `pip install ".[asr,test]"` без файла ограничений для Windows 3.11. `doctor` пробует оба кодировщика и отдельно показывает, видит ли CTranslate2 CUDA. Явный выбор `--encoder cpu` или `--device cpu` полностью исключает соответствующее GPU-ускорение. При автоматическом выборе переключение на CPU сопровождается сообщением в stderr.

`doctor --test-asr --model DIR --device cuda --json` запускает короткий тест распознавания и проверяет загрузку библиотек вместе с моделью. Требования к DLL и варианты их установки описаны в документации [Faster Whisper](https://github.com/SYSTRAN/faster-whisper#gpu).

Для установки проверенных Windows-библиотек в виртуальное окружение используйте `pip install -c requirements-win311.txt ".[asr,cuda,test]"`. Дополнение `cuda` загружает примерно 1,3 ГБ библиотек NVIDIA. Папки NVIDIA из виртуального окружения определяются автоматически. Для DLL в отдельных каталогах укажите пути через `CUTONAUT_CUDA_DLL_DIRS`, разделив их точкой с запятой.

Для распознавания подготовьте локальный каталог модели Faster Whisper в формате CTranslate2 с `model.bin`, `config.json`, `tokenizer.json` и словарём модели. Подойдут, например, мультиязычные [faster-whisper-small](https://huggingface.co/Systran/faster-whisper-small) или [faster-whisper-large-v3-turbo](https://huggingface.co/mobiuslabsgmbh/faster-whisper-large-v3-turbo). Передайте каталог через `--model` или `CUTONAUT_ASR_MODEL`. Cutonaut также ищет готовые модели в локальном кеше Hugging Face. Исходные записи остаются на компьютере, распознавание использует только локальные веса.

## Первый монтаж

Демонстрация создаёт короткую синтетическую запись, анализ, план, предпросмотр, итоговый MP4 и отчёт.

```powershell
.\.venv\Scripts\python.exe examples\demo.py cutonaut-demo
```

Для своей записи агент может выполнить полный цикл через терминал. В режиме ручного прокси передайте внешнему редактору каталог, возвращённый `export`, и сохраните его ответ как `edit_plan.json`.

```powershell
& $cutonaut -p "Мой проект" analyze --input "D:\Видео\Встреча друзей.mp4" --language ru --require-asr --json
& $cutonaut -p "Мой проект" export --json
& $cutonaut -p "Мой проект" validate edit_plan.json --json
& $cutonaut -p "Мой проект" preview edit_plan.json --start-ms 0 --end-ms 10000 --json
& $cutonaut -p "Мой проект" render edit_plan.json --json
```

Укажите границы preview внутри смонтированной длительности или опустите их для всего ролика. `analyze --require-asr` завершается ошибкой, если нет локальных весов или необходимых зависимостей. Без этого флага команда может продолжить анализ звука и сцен и укажет в результате статус транскрипции. `analyze --skip-asr` явно выбирает монтаж без распознавания.

Для следующей версии сохраните полный новый план с новым `plan_id` и `parent_plan_id` предыдущей сохранённой ревизии. Используйте тот же `analysis_id`. Менять файлы транскрипции не требуется.

После переименования открывайте существующие проекты командой `cutonaut -p PROJECT status --json`. Планы, кеш и идентификаторы используются в прежнем виде. Подробности совместимости приведены в [документации CEP](docs/PROTOCOL.md#совместимость-после-переименования).

## Документация

- [CLI](docs/CLI.md)
- [Протокол и возможности](docs/PROTOCOL.md)
- [Сценарий автономного агента](AGENT_GUIDE.md)
- [Разработка](AGENTS.md)
- [Фактический статус реализации и проверок](IMPLEMENTATION_STATUS.md)

Тесты запускаются командой `.\.venv\Scripts\python.exe -m pytest -q`. Для схем используйте `python -m cutonaut.contracts`.
