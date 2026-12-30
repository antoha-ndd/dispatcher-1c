[Диспетчер 1С](../README.md) / [Руководство](README.md) / Для разработчиков

# Запуск из исходников, сборка и проверка выпуска

Для эксплуатации скачайте [готовый пакет](start.md). Ниже приведены команды для разработчика в PowerShell из корня репозитория на Windows x64. Они не требуют доступа к рабочему профилю Диспетчера.

## Карта проекта

| Что нужно изменить или проверить | Где искать |
|---|---|
| Точка входа, HTTP и очередь | [app.py](../webapp/app.py), [launch.py](../webapp/launch.py), [scheduler.py](../webapp/scheduler.py), [job_reports.py](../webapp/job_reports.py) |
| Панель и вход | [index.html](../webapp/static/index.html), [login.html](../webapp/static/login.html), [accounts.py](../webapp/accounts.py) |
| Конфигуратор, COM и правила обновления | [engine.py](../webapp/engine.py), [com_bridge.py](../webapp/com_bridge.py), [update_policy.py](../webapp/update_policy.py) |
| Серверы 1С и дежурный экран | [servers.js](../webapp/static/servers.js), [cluster_admin.py](../webapp/cluster_admin.py), [cluster_monitor.py](../webapp/cluster_monitor.py), [cluster_watch.py](../webapp/cluster_watch.py), [rac_io.py](../webapp/rac_io.py) |
| Копии, СУБД и внешние хранилища | [backup_center.py](../webapp/backup_center.py), [native_backups.py](../webapp/native_backups.py), [archive_storage.py](../webapp/archive_storage.py) |
| MCP, права инструментов и CLI | [mcp_server.py](../webapp/mcp_server.py), [mcp_groups.py](../webapp/mcp_groups.py), [mcp_access.py](../webapp/mcp_access.py), [cli.py](../webapp/cli.py) |
| Связи и установка обновлений | [nodes.py](../webapp/nodes.py), [node_updates.py](../webapp/node_updates.py), [release_update.py](../webapp/release_update.py) |
| Версия, состав и идентификатор | [version.py](../webapp/version.py), [build_release.py](../webapp/build_release.py), [build_identity.py](../webapp/build_identity.py) |

Веб-панель поставляется из `webapp/static`. Для её запуска не нужна сборка Node.js. Установщик, служба и переносимый экземпляр используют отдельные от репозитория рабочие каталоги. [Сравнить способы запуска](service.md#profile).

## Адаптер отладки

Сборка включает `webapp/OnecDebugAdapter.exe` и `webapp/debug-notices.txt`. Для пересборки из корня проекта выполните `py -3.12 debug-adapter/build.py`. Нужны Git, SDK .NET 10.0.405 и доступ к GitHub и NuGet. Скрипт берёт фиксированный коммит, применяет [изменения Диспетчера](../debug-adapter/dispatcher.patch) и проверяет закреплённые зависимости. Можно задать `--dotnet`, `--source` для локального каталога NuGet и `--output` для сверки сборок. Проверка двух независимых сборок Windows x64 дала SHA-256 `9460234d1686ec48cca78ddc7ebdc4de13da033a102988f14dcc2d36c7d57c44`.

Запустите из webapp в окружении проекта `python -m unittest test_debug test_mcp_groups`. Испытания на одноразовых базах требуют установленной платформы и интерактивного рабочего стола. Для них используйте `python test_debug_e2e.py "C:\Program Files\1cv8\8.3.27.2074\bin\1cv8.exe"` и `python test_debug_browser.py` (Playwright). Для свободного запуска отладчика в готовом пакете SDK и редактор не требуются.

## Изолированный запуск

Понадобятся Git и Python. Пример использует Python 3.12 x64. Для реальных операций установите лицензированную платформу 1С. Проверьте, что порт 18891 свободен, а каталог данных новый. При повторном запуске используйте оставшийся путь только для продолжения того же опыта.

~~~powershell
py -3.12 -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -r webapp/agent-requirements.txt
$profilePath = Join-Path $env:TEMP ("dispatcher-demo-" + [guid]::NewGuid().ToString('N'))
$profilePath
& $py -B webapp/app.py --port 18891 --data $profilePath
~~~

Откройте [локальную панель стенда](http://127.0.0.1:18891/) и создайте администратора. Не импортируйте реестр с действующими расписаниями, паролями и связями. В другом окне PowerShell проверьте `Invoke-RestMethod http://127.0.0.1:18891/api/health`. Для остановки после завершения заданий выполните `.\.venv\Scripts\python.exe -B webapp/cli.py --port 18891 --user admin stop --confirm`, заменив логин своим.

## Проверки до сборки

~~~powershell
$py = '.\.venv\Scripts\python.exe'
& $py -B -m unittest discover -s webapp
& $py -m pip install playwright
& $py -m playwright install chromium
& $py -B webapp/test_overview_browser.py
& $py -B webapp/test_cluster_browser.py
& $py -B webapp/test_commands_browser.py
& $py -B webapp/test_watch_browser.py
~~~

Проверьте итоговое число тестов и строку `skipped`. Для остальных сценариев интерфейса запускайте файлы `webapp/test_*browser.py` по отдельности. Тесты, изменяющие базы и хранилища, запускайте только на стенде. Параметры дополнительных проверок задаются в окружении тестового процесса.

| Переменная | Значение и назначение |
|---|---|
| `TEST_DEV_1CV8`, `TEST_USERS_1CV8`, `DISPATCHER_METADATA_TEST_PLATFORM` | Полный путь к тестовому `1cv8.exe` для проверок разработки, пользователей и метаданных соответственно |
| `DISPATCHER_PG_BIN` | Папка двоичных файлов тестовой установки PostgreSQL |
| `V8UNPACK_FIXTURES` | Каталог с тестовыми файлами CF, CFE, EPF и ERF, которые разрешено обрабатывать |
| `DISPATCHER_TEST_ARCHIVE_TRANSPORTS` | `1` включает локальные SFTP, FTP и WebDAV. Нужны rclone и ssh-keygen. |
| `DISPATCHER_TEST_WEBDAV` | `1` включает отдельный сценарий WebDAV |

Для полного сценария платформы есть `webapp/test_platform_e2e.py`. Он запускается отдельно от обычного обнаружения тестов. Перед запуском прочитайте `--help` и проверьте доступность тестовых лицензий 1С.

## Собрать переносимую версию

Понадобятся компилятор `%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319\csc.exe` и два исходных ZIP без перепаковки. Адреса для загрузки покажет `webapp/build_release.py --help` при запуске через Python. Сборщик сверяет суммы CPython, rclone и закреплённых колёс Python. По умолчанию колёса скачиваются с PyPI. Для автономной сборки подготовьте файлы из `AGENT_WHEELS` и передайте каталог через `--agent-wheels`.

~~~powershell
$py = '.\.venv\Scripts\python.exe'
$buildArgs = @(
    '--runtime', '.build\python-3.14.10-embed-amd64.zip',
    '--rclone', '.build\rclone-v1.76.0-windows-amd64.zip',
    '--output', 'release\local'
)
& $py -B webapp/build_release.py @buildArgs --allow-dirty
~~~

Локальный пакет имеет суффикс `-dev.zip`. Для проверки установщиков дополнительно передайте `--installer --wix-dir ПАПКА_WIX`. Нужны WiX Toolset 3.14, `candle.exe`, `light.exe`, `WixUIExtension.dll` и `WixUtilExtension.dll`.

### Подготовить публикуемую сборку

1. Сверьте номер в `version.py`, изменения в справке и интерфейсе, [каталог инструментов](tools.md), [схемы](mcp-schemas.json), [лицензию](../LICENSE.md) и [сторонние компоненты](../THIRD_PARTY.md). Обновите снимки с учебными данными и проверьте ссылки.
2. Зафиксируйте согласованный набор файлов. Для выпуска нужен чистый состав поставки и тег `vX.Y.Z` на текущем коммите. Ведите сборку в отдельном каталоге. Уберите `--allow-dirty`. Для поддержки обновления службы соберите также MSI и Setup.exe.
3. Проверьте `release-manifest.json` внутри ZIP, хеш каждого элемента `files` и три файла `.sha256`. В ZIP попадают `webapp/README.md` как `README.md`, ещё четыре технических руководства, `LICENSE.md` и `THIRD_PARTY.md`. Иллюстрированное руководство `docs/` и корневой README публикуются через репозиторий.
4. Сравните идентификатор и каталог из `/api/health` с результатом на тех же исходниках. Для `build.id` важны точные байты кода и статики, включая переводы строк. Изменение только Markdown меняет суммы соответствующих файлов в манифесте и самого пакета. Для проверки документов сверяйте именно их.

<a id="acceptance"></a>
## Приёмка готового ZIP

Пример предполагает, что подлинный ZIP находится по указанному пути, а рабочие исходники соответствуют сборке. `test_distribution.py` создаёт тестовую базу и запускает настоящую платформу. `test_fleet_distribution.py` проверяет пару отдельных экземпляров. Для миграции передайте ему вторым аргументом путь к ZIP предыдущей версии.

~~~powershell
$py = '.\.venv\Scripts\python.exe'
$zip = 'release\github-v1.6.61\Dispatcher1C-1.6.61-win-x64.zip'
& $py -B webapp/test_distribution.py $zip
if ($LASTEXITCODE -ne 0) { throw 'Проверка ZIP не прошла' }
& $py -B webapp/test_fleet_distribution.py $zip
~~~

### Объём проверки 1.6.61

В основном прогоне прошли 410 тестов Python, 7 проверок требуют отдельного окружения. На временных файловых базах 1С 8.3.27.2074 и 8.5.1.1343 проверены условный останов, чтение и изменение переменной, шаг, повторное подключение, автоматический сценарий и ограничение времени паузы. Для панели проверены ширины 390, 1024 и 1440 пикселей. Клиент-серверный сеанс отладки в эти проверки не входил.

### Объём проверки 1.6.60

Прошли все 412 тестов Python. В основном прогоне прошли 405 проверок, ещё 7 выполнены отдельно с тестовой 1С, временным PostgreSQL, файлом CF для v8unpack и локальными хранилищами SFTP, FTP и WebDAV. В Chromium проверены общий экран серверов, команды кластера, дежурный экран, переходы по прежним ссылкам и мобильная навигация.

На официальном ZIP проверены HTTP, MCP, реальная 1С через COM и Конфигуратор, работа с BSL и копии DT/ZIP. На отдельных профилях проверены обновление связанной пары и переход с 1.6.56. С каталогом ZIP сверены все 180 схем MCP. Примеры PowerShell для проверки пакета, версии и файлов выполнены на тестовом экземпляре.

### Проверка раздела «Серверы 1С»

Проверьте переход от сводки к конкретному профилю, сохранение выбора на вкладках, поиск сеанса и команды администратора. Убедитесь, что в сводке отсутствуют команды изменения, а старые закладки открывают нужный сервер и вкладку. На узком экране проверьте список **Вкладка** и дежурный экран.

Отдельно проверяйте конфигурацию целевой площадки, включая рабочую СУБД, права VSS, доступ через внешнюю сеть и автоматическое обновление службы по расписанию. Проверка ZIP не охватывает все эти условия. Для установленной службы пройдите [проверку файлов](service.md#verify) и [приёмку после обновления](release.md#установка-и-приёмка).

[Руководство](README.md) · [Техническое описание](../webapp/README.md) · [Диагностика](troubleshooting.md)
