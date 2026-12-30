# Сторонние компоненты

В версии 1.6.61 добавлен OnecDebugAdapter.exe из [yellow-hammer/onec-debug-adapter](https://github.com/yellow-hammer/onec-debug-adapter/tree/216376bccc1f949d5b6d8eb968faf29aff5adfa3) на базе [akpaevj/onec-debug-adapter](https://github.com/akpaevj/onec-debug-adapter) под MIT. Изменения Диспетчера охватывают отбор пользователей, паузу, сопоставление потоков и отключение предметов. Зависимости включают .NET 10.0.16, RestSharp 114.1.0, Newtonsoft.Json 13.0.4 и Microsoft.VisualStudio.Shared.VSCodeDebugProtocol 18.0.10427.1. Уведомления приведены в debug-notices.txt. Для использования библиотеки DAP необходимо принять [условия Microsoft](https://go.microsoft.com/fwlink/?linkid=832965).

[Лицензия Диспетчера](LICENSE.md) относится к собственным материалам проекта. Каждый сторонний компонент сохраняет свои условия использования и уведомления. Ниже приведён состав поставки Windows x64 **1.6.59**, проверенный по [архиву выпуска](https://github.com/antoha-ndd/dispatcher-1c/releases/tag/v1.6.59). Пути отсчитываются от папки с `Dispatcher1C.exe`.

## Среда, транспорт и терминал

| Компонент | Назначение | Условия в поставке |
|---|---|---|
| [CPython 3.14.10](https://www.python.org/downloads/windows/) | Встроенная среда Windows x64 | `runtime/LICENSE.txt`, включая условия PSF и уведомления о компонентах Python |
| [rclone 1.76.0](https://github.com/rclone/rclone/tree/v1.76.0) | Доставка и получение архивов | MIT, раздел License в `tools/README.txt` |
| [xterm.js 6.0.0](https://github.com/xtermjs/xterm.js) | Терминал в браузере | MIT, `static/xterm-LICENSE.txt`, [копия в исходниках](https://github.com/antoha-ndd/dispatcher-1c/blob/main/webapp/static/xterm-LICENSE.txt) |

## Библиотеки Python

Все пути последнего столбца расположены внутри `agent_vendor/`. Точный текст условий смотрите в файлах конкретной версии. В столбце «Лицензия» приведены обозначения из метаданных или текста поставки.

| Пакет | Лицензия | Файл или каталог |
|---|---|---|
| [v8unpack 1.2.13](https://github.com/saby-integration/v8unpack) | MIT | `v8unpack-1.2.13.dist-info/licenses/LICENSE` |
| [Paramiko 4.0.0](https://github.com/paramiko/paramiko/tree/4.0.0) | LGPL-2.1 | `paramiko-4.0.0.dist-info/licenses/LICENSE` |
| websockets 16.0 | BSD-3-Clause | `websockets-16.0.dist-info/licenses/LICENSE` |
| cryptography 51.0.1 | Apache-2.0 или BSD-3-Clause | `cryptography-51.0.1.dist-info/licenses/`, включая `LICENSE.APACHE` и `LICENSE.BSD` |
| bcrypt 5.1.0 | Apache-2.0 | `bcrypt-5.1.0.dist-info/licenses/LICENSE` |
| cffi 2.1.1 | MIT-0 | `cffi-2.1.1.dist-info/licenses/LICENSE` |
| colorama 0.4.6 | BSD-3-Clause | `colorama-0.4.6.dist-info/licenses/LICENSE.txt` |
| Invoke 3.0.3 | BSD-2-Clause | `invoke-3.0.3.dist-info/licenses/LICENSE` |
| pycparser 3.12 | BSD-3-Clause | `pycparser-3.12.dist-info/licenses/LICENSE` |
| PyNaCl 1.6.2 | Apache-2.0 | `pynacl-1.6.2.dist-info/licenses/LICENSE`, также `pynacl-1.6.2.dist-info/licenses/licenses/LICENSE.libsodium.txt` |
| tqdm 4.70.0 | MPL-2.0 и MIT | `tqdm-4.70.0.dist-info/licenses/LICENCE` |

Paramiko поставляется отдельными исходными файлами в `agent_vendor/paramiko`. Пользователь сохраняет право заменять и изменять библиотеку, а также отлаживать такие изменения на условиях её лицензии. Интеграция Saby v8unpack с Диспетчером находится в `v8worker.py`.

## Префикс совместимости 1С

Файл [v8prefix.py](https://github.com/antoha-ndd/dispatcher-1c/blob/v1.6.59/webapp/v8prefix.py) содержит в сжатом виде префикс из [placeholder216.cpp проекта e8tools/v8unpack](https://github.com/e8tools/v8unpack/blob/v.3.0.43/src/placeholder216.cpp). Для этого файла действует [Mozilla Public License 2.0](https://www.mozilla.org/MPL/2.0/). Его исходный текст включён в поставку. Сохраняйте уведомление в начале файла.

## Как проверить свою сборку

Версии и SHA-256 исходных архивов и пакетов зафиксированы в [build_release.py](https://github.com/antoha-ndd/dispatcher-1c/blob/v1.6.59/webapp/build_release.py) и [cloud.py](https://github.com/antoha-ndd/dispatcher-1c/blob/v1.6.59/webapp/cloud.py). Файл `release-manifest.json` содержит идентификатор коммита, тег и SHA-256 распакованных файлов. Для другой версии выбирайте её [тег](https://github.com/antoha-ndd/dispatcher-1c/tags) и уведомления из её дистрибутива.

Платформа и конфигурации 1С, серверы СУБД и внешние клиентские утилиты устанавливаются отдельно. Проект `concept-ui` использует собственные зависимости из `package-lock.json`. Его код и пакеты npm в дистрибутив Диспетчера 1.6.59 не включены.
