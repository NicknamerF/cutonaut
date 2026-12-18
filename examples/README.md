# Примеры обмена

`edit_plan.json` и `evidence_request.json` используют ID синтетической записи `demo_source`. Скрипт `demo.py` создаёт запись, подставляет ID фактического анализа и выполняет весь цикл через CLI.

`synthetic-output/` содержит полученные на этой записи примеры Analysis Manifest, Capabilities, Evidence Response и Render Report. Имена относительных файлов в ответе можно воспроизвести запуском скрипта.

`keyframes.json` — композиция CEP 1.2 для того же синтетического источника. В ней есть резкий punch-in, плавное приближение с резким возвратом, панорамирование crop, короткая тряска, движущаяся маска размытия, push и два текстовых слоя. Скрипт копирует шаблон из каталога `cutonaut/examples` в проект, подставляет `analysis_id` и рендерит ролик. Путь к ролику доступен в поле `keyframes_output`.

Run `cutonaut guide topics` for the editing index, then `cutonaut guide topics sound` (or `--language ru`) for one topic. `cutonaut examples sound-bridge` gives a CEP 1.2 J/L-cut plan. Bind the project, analysis, source and stream IDs to a local recording at least three seconds long.

Вызовите `cutonaut guide topics`, чтобы увидеть темы, затем `cutonaut guide topics sound --language ru`, чтобы прочитать один раздел. `cutonaut examples sound-bridge` выводит план CEP 1.2 с J/L-склейками. Подставьте ID проекта и анализа, ID записи длительностью от трёх секунд и номера её потоков.

`cutonaut examples sequence-mix` gives a self-contained synthetic CEP 1.2 composition with a nested scene, adjustment, bus automation and all four delivery kinds. Set the current `project_id` and `analysis_id` before validation.

`cutonaut examples sequence-mix` выводит синтетическую композицию CEP 1.2 с вложенной сценой, adjustment, автоматизацией шины и четырьмя видами выгрузки. Перед валидацией укажите текущие `project_id` и `analysis_id`.
