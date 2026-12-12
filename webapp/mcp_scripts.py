"""PowerShell source, syntax and execution plans for MCP workspaces."""
import base64
import hashlib
import json
import os
from pathlib import PureWindowsPath
import re
import subprocess

import mcp_files as files
from mcp_access import Denied


SOURCE_LIMIT = 48 * 1024
POWER_SHELL = "WindowsPowerShell/v1.0/powershell.exe"
PARAMETER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
STRING = {"type": "string"}
CONFIRM = {"type": "boolean", "const": True}
ROOT_PATH = dict(root=STRING, path=STRING)
SHA = dict(type="string", pattern=r"^[a-fA-F0-9]{64}$")
RUN_ID = dict(id=dict(type="string", pattern=r"^[a-f0-9]{32}$"))
SOURCE = dict(type="string", maxLength=SOURCE_LIMIT)

SPECS = {
    "os_script_list": ("read", "Найти сценарии .ps1 в разрешённом каталоге.",
                       dict(root=STRING, path=dict(type="string", default=""),
                            limit=dict(type="integer", minimum=1, maximum=200, default=100))),
    "os_script_get": ("read", "Прочитать текст и SHA-256 сценария PowerShell из каталога профиля.", ROOT_PATH),
    "os_script_validate": ("read", "Проверить синтаксис текста PowerShell и получить имена параметров.",
                           dict(source=SOURCE)),
    "os_script_save": ("write", "Создать сценарий .ps1 из текста. Для замены укажите SHA-256 прочитанной версии.",
                       dict(**ROOT_PATH, source=SOURCE,
                            expected_sha256=dict(type="string", pattern=r"^(?:[a-fA-F0-9]{64})?$", default=""),
                            confirm=CONFIRM)),
    "os_script_delete": ("delete", "Удалить указанную версию сценария PowerShell.",
                         dict(**ROOT_PATH, expected_sha256=SHA, confirm=CONFIRM)),
    "os_script_run": ("script_run", "Запустить прочитанную версию сценария PowerShell с именованными параметрами. "
                      "Возвращает id запуска для os_script_status.",
                      dict(**ROOT_PATH, sha256=SHA, confirm=CONFIRM,
                           parameters=dict(type="object", default={}, maxProperties=24,
                                           additionalProperties=dict(type=["string", "boolean", "integer"])),
                           timeout=dict(type="integer", minimum=1, maximum=600, default=60))),
    "os_script_status": ("script_run", "Получить статус, код завершения и последние строки stderr и stdout. "
                         "Укажите wait, чтобы подождать завершения до 20 секунд.",
                         dict(**RUN_ID, wait=dict(type="integer", minimum=0, maximum=20, default=0))),
    "os_script_stop": ("script_run", "Остановить собственный запуск сценария вместе с дочерними процессами.",
                       dict(**RUN_ID, confirm=CONFIRM)),
}
READ_ONLY = {"os_script_list", "os_script_get", "os_script_validate", "os_script_status"}
DESTRUCTIVE = {"os_script_save", "os_script_delete", "os_script_run", "os_script_stop"}

UTF8 = "[Console]::InputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)\n"
PARSE = UTF8 + r"""
$source = [Console]::In.ReadToEnd()
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseInput($source, [ref]$tokens, [ref]$errors)
$parameters = @($ast.ParamBlock.Parameters | ForEach-Object {
    if ($_ -ne $null) {
        $type = @($_.Attributes | Where-Object { $_ -is [System.Management.Automation.Language.TypeConstraintAst] })
        [ordered]@{name=$_.Name.VariablePath.UserPath; type=$(if ($type.Count) { $type[0].TypeName.FullName })}
    }
})
$issues = @($errors | ForEach-Object {
    [ordered]@{message=$_.Message; line=$_.Extent.StartLineNumber; column=$_.Extent.StartColumnNumber}
})
[Console]::Write((ConvertTo-Json -Compress -Depth 4 -InputObject @{
    valid=($issues.Count -eq 0); diagnostics=$issues; parameters=$parameters
}))
"""
RUN = UTF8 + r"""
$ErrorActionPreference = 'Stop'
try {
    $launch = ConvertFrom-Json -InputObject $env:DISPATCHER_MCP_SCRIPT_LAUNCH
    Remove-Item Env:\DISPATCHER_MCP_SCRIPT_LAUNCH
    $bound = @{}
    foreach ($parameter in $launch.parameters.PSObject.Properties) {
        $bound[$parameter.Name] = $parameter.Value
    }
    $global:LASTEXITCODE = 0
    & $launch.path @bound
    $success = $?
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    if (!$success) { exit 1 }
} catch {
    [Console]::Error.WriteLine($_.ToString())
    exit 1
}
"""


def command(text):
    encoded = base64.b64encode(text.encode("utf-16-le")).decode("ascii")
    return ("-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded)


def encoded_source(source):
    if "\0" in source:
        raise ValueError("Текст сценария содержит нулевые символы.")
    data = source.encode("utf-8-sig")
    if len(data) > SOURCE_LIMIT:
        raise ValueError("Размер текста сценария превышает 48 КиБ.")
    return data


def syntax(executable, source):
    data = encoded_source(source)[3:]
    result = subprocess.run([executable, *command(PARSE)], input=data, capture_output=True,
                            timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise ValueError("Не удалось проверить синтаксис PowerShell.")
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise ValueError("PowerShell не вернул результат разбора сценария.") from None


def script_path(value):
    if PureWindowsPath(value).suffix.lower() != ".ps1":
        raise ValueError("Укажите файл PowerShell с расширением .ps1.")
    return value


def snapshot(workspaces, filename, st):
    if st.st_size > SOURCE_LIMIT:
        raise ValueError("Размер сценария превышает 48 КиБ. Используйте файловые инструменты MCP.")
    with workspaces.open_file(filename, st) as source:
        data = source.read(SOURCE_LIMIT + 1)
        workspaces.unchanged(filename, source, files.signature(st))
    return data


def metadata(root, path, st, data):
    return dict(root=root, path=path, size=len(data), modified_ns=st.st_mtime_ns,
                sha256=hashlib.sha256(data).hexdigest())


def decode_source(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    elif data.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
    else:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            encoding = "mbcs"
        else:
            encoding = "utf-8"
    try:
        text = data.decode(encoding)
    except UnicodeError:
        raise ValueError("Сохраните сценарий в UTF-8 с BOM или UTF-16 с BOM.") from None
    if "\0" in text:
        raise ValueError("Файл содержит двоичные данные.")
    return text, encoding


def get(workspaces, policy, root, path):
    filename, st = workspaces.path(policy, root, script_path(path), "read")
    data = snapshot(workspaces, filename, st)
    source, encoding = decode_source(data)
    return dict(**metadata(root, path, st, data), source=source, encoding=encoding)


def require_version(data, expected):
    if not files.SHA256.fullmatch(expected) or hashlib.sha256(data).hexdigest() != expected.lower():
        raise ValueError("Версия сценария изменилась. Прочитайте его и повторите запрос.")


def save(workspaces, access, policy, root, path, source, confirm, expected_sha256=""):
    if confirm is not True:
        raise ValueError("Подтвердите сохранение сценария.")
    path = script_path(path)
    data = encoded_source(source)
    with workspaces.lock:
        target, original = workspaces.path(policy, root, path, "write", missing=True)
        if original is not None:
            workspaces.path(policy, root, path, "replace")
            require_version(snapshot(workspaces, target, original), expected_sha256)
        elif expected_sha256:
            raise ValueError("Сценарий был удалён. Начните создание без expected_sha256.")
        transfer = workspaces.begin(access, policy, "upload", root, path, len(data),
                                    hashlib.sha256(data).hexdigest(), replace=original is not None, confirm=True)
        identifier = transfer["id"]
        try:
            saved_original = workspaces.transfers[identifier].original
            if saved_original != (files.signature(original) if original else None):
                raise ValueError("Версия сценария изменилась. Прочитайте его и повторите запрос.")
            for offset in range(0, len(data), files.CHUNK):
                workspaces.upload(access, policy, identifier, offset, data[offset:offset + files.CHUNK])
            result = workspaces.commit(access, policy, identifier)
        finally:
            if identifier in workspaces.transfers:
                workspaces.drop(identifier)
        return dict(root=root, path=path, **result)


def delete(workspaces, policy, root, path, expected_sha256, confirm):
    if confirm is not True:
        raise ValueError("Подтвердите удаление сценария.")
    with workspaces.lock:
        target, st = workspaces.path(policy, root, script_path(path), "delete")
        require_version(snapshot(workspaces, target, st), expected_sha256)
        if files.signature(files.inspected(target)) != files.signature(st):
            raise ValueError("Версия сценария изменилась. Прочитайте его и повторите запрос.")
        target.unlink()
    return {"ok": True}


def executable_root(policy, root):
    if not policy["roots"].get(root, {}).get("run_scripts"):
        raise Denied("Профиль ОС не разрешает запуск сценариев в выбранном каталоге.")


def run_input(workspaces, policy, root, path, sha256, confirm, parameters):
    if confirm is not True:
        raise ValueError("Подтвердите запуск сценария.")
    executable_root(policy, root)
    if len(parameters) > 24 or len({key.casefold() for key in parameters}) != len(parameters):
        raise ValueError("Укажите до 24 различных именованных параметров.")
    for key, value in parameters.items():
        if (not PARAMETER.fullmatch(key) or type(value) not in (str, bool, int)
                or isinstance(value, str) and (len(value) > 1024 or "\0" in value)
                or type(value) is int and not -(2**31) <= value < 2**31):
            raise ValueError("Проверьте имена и значения параметров PowerShell.")
    serialized = json.dumps(parameters, ensure_ascii=False)
    if len(serialized) > 8192:
        raise ValueError("Сократите суммарную длину параметров сценария до 8192 символов.")
    filename, st = workspaces.path(policy, root, script_path(path), "read")
    data = snapshot(workspaces, filename, st)
    require_version(data, sha256)
    _, encoding = decode_source(data)
    if encoding == "utf-8" and not data.isascii():
        data = b"\xef\xbb\xbf" + data
    return filename, data


def environment(snapshot_path, parameters):
    return {**os.environ, "DISPATCHER_MCP_SCRIPT_LAUNCH": json.dumps(
        {"path": str(snapshot_path), "parameters": parameters}, ensure_ascii=False)}


def decode_output(data):
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("oem", errors="replace")
