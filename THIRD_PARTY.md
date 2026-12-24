# Сторонние компоненты

Лицензия «Диспетчера 1С» действует только на собственные материалы проекта. Права на перечисленные ниже компоненты сохраняются за их авторами. Ссылки на файлы внутри дистрибутива приведены относительно папки установки.

| Компонент | Где найти условия и исходный код |
|---|---|
| [Python](https://www.python.org/downloads/) | Встроенная среда Windows, файл `runtime/LICENSE.txt`. |
| [rclone](https://github.com/rclone/rclone) | MIT, уведомление и текст лицензии в `tools/README.txt`. |
| [xterm.js](https://github.com/xtermjs/xterm.js) | MIT, файл `static/xterm-LICENSE.txt` в дистрибутиве и [копия в репозитории](https://github.com/antoha-ndd/dispatcher-1c/blob/main/webapp/static/xterm-LICENSE.txt). |
| [Saby v8unpack](https://github.com/saby-integration/v8unpack) | MIT, библиотека и лицензия в `agent_vendor`. Изменения интеграции находятся в `v8worker.py`. |
| [e8tools/v8unpack](https://github.com/e8tools/v8unpack/tree/v.3.0.43) | [MPL 2.0](https://www.mozilla.org/MPL/2.0/). Файл [v8prefix.py](https://github.com/antoha-ndd/dispatcher-1c/blob/v1.6.55/webapp/v8prefix.py) содержит префикс из [placeholder216.cpp](https://github.com/e8tools/v8unpack/blob/v.3.0.43/src/placeholder216.cpp) в сжатом виде и распространяется на условиях MPL 2.0. Исходный текст файла включён в поставку. |
| [Paramiko](https://github.com/paramiko/paramiko/tree/4.0.0) | LGPL, библиотека поставляется в виде отдельных исходных файлов в `agent_vendor/paramiko`. Пользователь сохраняет право заменять и изменять библиотеку, а также отлаживать такие изменения на условиях её лицензии. |
| bcrypt, cffi, colorama, cryptography, Invoke, pycparser, PyNaCl, tqdm, websockets | Уведомления и лицензии включены в каталоги `agent_vendor/*.dist-info/licenses/`. В отдельном архиве HTTP-шлюза лицензия websockets находится в `websockets-*.dist-info/licenses/`. |

Точные версии и контрольные суммы пакетов приведены в [сценарии сборки](https://github.com/antoha-ndd/dispatcher-1c/blob/v1.6.55/webapp/build_release.py). Для каждого выпуска можно получить исходные файлы по соответствующему тегу [репозитория](https://github.com/antoha-ndd/dispatcher-1c/tags).
