import ctypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import job_control
import job_reports
import work_cleanup
import tempfile
import zipfile

from engine import backup_capacity, backup_writer, protect, sha


def utility(name):
    executable = shutil.which(name)
    if not executable and name in ("pg_dump", "pg_restore", "psql"):
        root = Path(os.environ["ProgramFiles"]) / "PostgreSQL"
        versions = sorted(
            root.glob("*/bin/" + name + ".exe"),
            key=lambda p: tuple(int(n) for n in p.parent.parent.name.split(".") if n.isdigit()),
            reverse=True,
        )
        executable = str(versions[0]) if versions else None
    if not executable and name == "sqlcmd":
        for variable in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
            install = os.environ.get(variable)
            if not install:
                continue
            root = Path(install)
            candidates = [root / "sqlcmd/sqlcmd.exe"]
            odbc = root / "Microsoft SQL Server/Client SDK/ODBC"
            candidates.extend(sorted(odbc.glob("*/Tools/Binn/SQLCMD.EXE"),
                                     key=lambda p: int(p.parents[2].name) if p.parents[2].name.isdigit() else 0,
                                     reverse=True))
            executable = next((str(path) for path in candidates if path.is_file()), None)
            if executable:
                break
    if not executable:
        raise ValueError(f"Для этой операции установите клиентскую утилиту {name} соответствующей версии.")
    return executable


def sqlcmd_text(data):
    if data.startswith((b"\xff\xfe",b"\xfe\xff")):
        return data.decode("utf-16",errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        codepage=ctypes.windll.kernel32.GetOEMCP()
        return data.decode(f"cp{codepage}",errors="replace")


def progress_values(output):
    return [int(value) for value in re.findall(
        r"(?i)(?<!\d)(100|[1-9]?\d)\s*(?:%|percent|процент|проц\.)",output)]


def sql_with_progress(args, options, folder):
    # sqlcmd -r 1 routes SQL informational messages to stderr. Read through
    # a separate handle so the child writer's file offset is never changed.
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        path=Path(temp)/"stats"
        last=0
        processed=0
        def poll():
            nonlocal last,processed
            if path.stat().st_size==processed:
                return
            with path.open("rb") as stream:
                stream.seek(max(0,processed-128))
                raw=stream.read()
                processed=stream.tell()
            for value in progress_values(sqlcmd_text(raw)):
                if value>last:
                    last=value
                    job_reports.log(folder,f"SQL Server · обработано {value}%")
        with path.open("wb") as stream:
            result=job_control.run(args,**options,stderr=stream,on_poll=poll)
        poll()
        if result.stderr is None:
            result.stderr=path.read_bytes()
        return result


def run(args, env=None, *, timeout=None, password="", capture=False, progress=None):
    try:
        options=dict(env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                     timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW)
        process=(sql_with_progress(args,options,progress) if progress else
                 job_control.run(args,**options,stderr=subprocess.PIPE))
    except subprocess.TimeoutExpired:
        raise ValueError(f"{Path(args[0]).stem}: истекло время ожидания подключения.") from None
    if process.returncode:
        command = Path(args[0]).stem
        message = (sqlcmd_text(process.stderr) if command.casefold()=="sqlcmd"
                   else process.stderr.decode("utf-8",errors="replace"))
        if password:
            message = message.replace(password,"••••")
        message = message[-1400:].strip()
        raise ValueError(f"{command}: код {process.returncode}. {message}")
    if capture:
        return sqlcmd_text(process.stdout)


def postgres_address(value):
    # libpq takes the port separately. Brackets distinguish an IPv6 host with a port.
    if value.startswith("["):
        match = re.fullmatch(r"\[([^\[\]]+)\](?::(\d+))?", value)
        if not match:
            raise ValueError("Неверный адрес PostgreSQL. Для IPv6 с портом используйте [адрес]:порт.")
        host, port = match.groups()
    elif value.count(":") == 1:
        host, port = value.split(":")
    else:
        host, port = value, None
    if not host or (port is not None and (not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535)):
        raise ValueError("Неверное имя сервера или порт PostgreSQL.")
    return host, port


def sql_share_directory(value):
    share = Path(value)
    unc = str(share)
    if (not unc.startswith("\\\\") or unc.startswith(("\\\\?\\", "\\\\.\\"))
            or any(ord(ch) < 32 for ch in unc) or not share.is_dir()):
        raise ValueError("Нужен существующий UNC-каталог с доступом для SQL Server и диспетчера.")
    return share


def connection_options(base, env, password):
    if base["sql_kind"]=="postgres":
        host,port=postgres_address(base["sql_host"])
        args=["--host",host,"--no-password"]
        if port:
            args.extend(["--port",port])
        if base["sql_user"]:
            args.extend(["--username",base["sql_user"]])
        if password:
            env["PGPASSWORD"]=password
        return args
    args=["-S",base["sql_host"]]
    if base.get("sql_trust_server_certificate"):
        args.append("-C")
    if base["sql_user"]:
        env["SQLCMDPASSWORD"]=password
        args.extend(["-U",base["sql_user"]])
    else:
        args.append("-E")
    return args


def check_connection(base):
    postgres=base["sql_kind"]=="postgres"
    method="PostgreSQL" if postgres else "Microsoft SQL Server"
    database="postgres" if postgres else "master"
    try:
        password=protect(base["sql_secret"] or b"",decrypt=True).decode()
        env=os.environ.copy()
        options=connection_options(base,env,password)
        if postgres:
            env["PGCONNECT_TIMEOUT"]="8"
            args=[utility("psql"),*options,"-X","--set=ON_ERROR_STOP=1","--dbname="+database,"--command=SELECT 1"]
        else:
            args=[utility("sqlcmd"),*options,"-b","-x","-l","8","-t","10","-d",database,"-Q","SELECT 1"]
        run(args,env,timeout=18,password=password)
    except (OSError,ValueError) as exc:
        return dict(method=method,ok=False,message=str(exc))
    return dict(method=method,ok=True,message=f"Запрос к базе {database} выполнен.")


def database_backup(base, folder, *, destination=None, relative=None):
    if base["kind"] != "server" or base["sql_kind"] not in ("postgres", "mssql"):
        raise ValueError("Выберите подключение к СУБД для серверной базы.")
    host, database = base["sql_host"], base["sql_database"]
    if not host or not database:
        raise ValueError("Не заданы сервер СУБД или имя базы.")
    if any(v.startswith("-") or any(ord(ch) < 32 for ch in v) for v in (host, database)):
        raise ValueError("Неверное имя базы или сервера СУБД.")
    password = protect(base["sql_secret"] or b"", decrypt=True).decode()
    env = os.environ.copy()
    options=connection_options(base,env,password)
    if base["sql_kind"] == "postgres":
        if "=" in database or "://" in database:
            raise ValueError("Укажите имя базы PostgreSQL без параметров подключения.")
        exe = utility("pg_dump")
        verifier = Path(exe).with_name("pg_restore.exe")
        if not verifier.is_file():
            verifier = utility("pg_restore")
        final = folder / "database.pgdump"
        if final.exists():
            raise ValueError("Резервная копия этого задания уже существует.")
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            dump = Path(temp) / "database.pgdump"
            cmd = [exe,*options,"--format=custom","--file",str(dump)]
            run([*cmd, "--", database], env)
            # Reading all records also exercises compressed table data beyond the TOC.
            run([str(verifier), "--file", os.devnull, str(dump)])
            dump.rename(final)
        return final

    with backup_writer():
        root = destination or folder
        return sql_backup(base, folder, root, root / (relative or "database.bak"), options, env, password)


SQL_BACKUP_INFO = """
SET NOCOUNT ON;
SELECT 'D1C_INFO', CONVERT(varchar(40),SERVERPROPERTY('ProductVersion')),
       CONVERT(int,SERVERPROPERTY('EngineEdition')), CONVERT(nvarchar(128),SERVERPROPERTY('Edition')),
       COALESCE((SELECT CONVERT(int,value_in_use) FROM sys.configurations
                 WHERE name='backup compression default'),0);
-- Keep the edition result even when the login cannot read msdb.
BEGIN TRY
    EXEC(N'SELECT TOP (5) ''D1C_HISTORY'', b.backup_size, b.compressed_backup_size
        FROM msdb.dbo.backupset AS b
        JOIN msdb.dbo.backupmediaset AS m ON m.media_set_id=b.media_set_id
        WHERE b.database_name=DB_NAME() AND b.database_guid=(
            SELECT database_guid FROM sys.database_recovery_status WHERE database_id=DB_ID())
          AND b.type=''D'' AND b.is_damaged=0 AND b.is_snapshot=0 AND m.is_compressed=1
          AND b.backup_size>0 AND b.compressed_backup_size>0
          AND b.backup_finish_date BETWEEN DATEADD(day,-30,GETDATE()) AND GETDATE()
        ORDER BY b.backup_finish_date DESC, b.backup_set_id DESC');
END TRY
BEGIN CATCH
    SELECT 'D1C_NO_HISTORY';
END CATCH;
"""


def supports_compression(version, engine, edition):
    # EngineEdition 2 also covers Web. Standard gained compression in 2008 R2.
    match = re.match(r"^(\d+)\.(\d+)(?:\.|$)", version)
    if not match:
        return False
    release = tuple(map(int, match.groups()))
    return (engine == "3" and release >= (10, 0) or
            engine == "2" and edition.startswith(("Standard", "Business Intelligence")) and release >= (10, 50))


def sql_backup_plan(output, requested, folder):
    version = engine = edition = ""
    default = False
    history = []
    for line in output.splitlines():
        parts = [part.strip() for part in line.split("|")]
        if len(parts) == 5 and parts[0] == "D1C_INFO":
            _, version, engine, edition, setting = parts
            default = setting == "1"
        elif len(parts) == 3 and parts[0] == "D1C_HISTORY" and all(re.fullmatch("[0-9]{1,18}", p) for p in parts[1:]):
            raw, packed = map(int, parts[1:])
            if raw and packed:
                history.append((raw, packed))
    supported = supports_compression(version, engine, edition)
    force = requested and supported
    mode = "запрошено сжатие" if force else "настройка SQL Server"
    if requested and not supported:
        mode += " (поддержка сжатия не подтверждена)"
    job_reports.log(folder, f"SQL Server {edition or 'неизвестной редакции'} {version} · {mode}")
    job_reports.event(folder, "facts", sql_edition=edition, sql_version=version, sql_compression_requested=force)
    if not (supported and (force or default) and len(history) >= 2):
        job_reports.log(folder, "Расчёт места по полному размеру файлов базы с запасом 10 % и 64 МиБ.")
        return force, None
    # Round up the worst observed compressed fraction in thousandths. Allow
    # for file preallocation, database growth and a change in data mix.
    fraction = max((packed * 1000 + raw - 1) // raw for raw, packed in history)
    peak = max(packed for _, packed in history)
    job_reports.log(folder, f"Расчёт места по истории сжатых BAK за 30 дней ({len(history)} шт.). "
                    "Запас 30 % и 64 МиБ, минимум треть размера файлов базы.")
    return force, (min(fraction, 1000), peak)


def sql_space_guard(budget, estimate, force):
    # Evaluate current allocation and the server default in the BACKUP batch.
    guard = "DECLARE @needed bigint=@bytes+@bytes/10; "
    if estimate:
        fraction, peak = estimate
        condition = "1=1" if force else ("EXISTS (SELECT 1 FROM sys.configurations "
                                         "WHERE name='backup compression default' AND CONVERT(int,value_in_use)=1)")
        guard += f"""
        IF {condition}
        BEGIN
            DECLARE @packed bigint=CEILING(@bytes*{fraction}.0/1000);
            IF @packed<{peak} SET @packed={peak};
            SET @packed=@packed+@packed*3/10;
            IF @packed<@bytes/3 SET @packed=@bytes/3;
            IF @packed<@needed SET @needed=@packed;
        END;
        """
    return guard + (
        f"IF @needed IS NULL OR @needed+67108864>{budget} "
        f"BEGIN RAISERROR(N'Недостаточно места для SQL-копии с учётом резерва. "
        f"Доступно для копии: {budget // 1024**2} МиБ.',16,1); RETURN; END; "
    )


def sql_backup_metrics(output, size, folder):
    # RESTORE HEADERONLY columns vary by server version. Read by name, never
    # use allocated database files as the uncompressed size of the backup.
    facts = dict(sql_bak_bytes=size, sql_verification="RESTORE VERIFYONLY с CHECKSUM выполнена")
    columns = []
    for line in output.splitlines():
        row = [part.strip() for part in line.split("|")]
        if "BackupSize" in row and "CompressedBackupSize" in row and "Compressed" in row:
            columns = row
        elif columns and len(row) == len(columns):
            values = dict(zip(columns, row))
            numbers = [values["BackupSize"], values["CompressedBackupSize"]]
            if values["Compressed"] not in ("0", "1") or not all(re.fullmatch("[0-9]{1,20}", n) for n in numbers):
                continue
            raw, packed = map(int, numbers)
            if raw and packed:
                facts.update(sql_compressed=values["Compressed"] == "1", sql_backup_bytes=raw,
                             sql_stored_bytes=packed, sql_compression_ratio=round(raw/packed, 3),
                             sql_saved_bytes=raw-packed, sql_saved_percent=round(100*(raw-packed)/raw, 2))
                break
    job_reports.event(folder, "facts", **facts)
    job_reports.log(folder, " · ".join(f"{key} — {value}" for key, value in job_reports.sql_backup_fields(facts)))


def sql_backup(base, folder, root, final, options, env, password):
    share = sql_share_directory(base["sql_share"])
    shared = share / ("dispatcher-" + folder.name + ".bak")
    if not root.is_dir():
        raise ValueError("Основной каталог копий недоступен.")
    final.parent.mkdir(parents=True, exist_ok=True)
    if shared.exists() or final.exists():
        raise ValueError("Файл этой копии уже существует.")
    # A local backup root can be the very same directory as the SQL UNC share.
    # In that case VERIFYONLY is followed by a rename on the local volume.
    in_place = share.samefile(root)
    budget = backup_capacity(share)
    if not in_place:
        budget = min(budget, backup_capacity(final.parent))
        if share.stat().st_dev == final.parent.stat().st_dev:
            budget //= 2
    escaped_path = str(shared).replace("'", "''")
    identifier = base["sql_database"].replace("]", "]]")
    cmd = [utility("sqlcmd"),"-b","-x","-r","1","-W","-w","65535","-s","|",*options]
    try:
        info = run([*cmd, "-h", "-1", "-l", "8", "-t", "15", "-Q", f"USE [{identifier}]; "+SQL_BACKUP_INFO],
                   env, password=password, timeout=25, capture=True)
    except ValueError:
        job_reports.log(folder, "Не удалось получить параметры SQL Server. Используется полный расчёт места.",
                        level="ВНИМАНИЕ")
        info = ""
    force, estimate = sql_backup_plan(info or "", base.get("sql_compression", True), folder)
    compression = ",COMPRESSION" if force else ""
    # Keep the guard and BACKUP in one batch so RETURN also prevents VERIFYONLY.
    query = (
        f"DECLARE @bytes bigint=(SELECT SUM(CONVERT(bigint,size))*8192 FROM [{identifier}].sys.database_files); "
        f"{sql_space_guard(budget, estimate, force)}"
        f"BACKUP DATABASE [{identifier}] TO DISK=N'{escaped_path}' WITH COPY_ONLY,CHECKSUM{compression},STATS=5; "
        f"RESTORE VERIFYONLY FROM DISK=N'{escaped_path}' WITH CHECKSUM; "
        f"BEGIN TRY RESTORE HEADERONLY FROM DISK=N'{escaped_path}'; END TRY "
        "BEGIN CATCH SELECT 'D1C_NO_HEADER'; END CATCH;"
    )
    job_reports.event(folder,"facts",sql_backup_host=base["sql_host"],sql_backup_database=base["sql_database"],sql_staging_file=str(shared))
    try:
        output = run([*cmd, "-Q", query], env, password=password, capture=True, progress=folder)
        size = shared.stat().st_size
        if not size:
            raise ValueError("SQL Server вернул пустой архив.")
        sql_backup_metrics(output or "", size, folder)
        if in_place:
            (root / shared.name).rename(final)
            job_reports.event(folder,"facts",sql_staging_cleanup="BAK перемещён в каталог копий")
            return final
        backup_capacity(final.parent, size)
        with work_cleanup.staging(final.parent) as temp:
            copy = temp / "database.bak"
            with shared.open("rb") as source,copy.open("wb") as target:
                job_control.copy_stream(source,target)
            if copy.stat().st_size != size or sha(shared) != sha(copy):
                raise ValueError("Контрольная проверка скопированного SQL-архива не прошла.")
            copy.rename(final)
    except Exception:
        if shared.exists():
            job_reports.log(folder,f"После ошибки остался промежуточный BAK: {shared}. Проверьте файл.",level="ВНИМАНИЕ")
            job_reports.event(folder,"facts",sql_staging_cleanup="Требуется проверка промежуточного BAK")
        raise
    try:
        shared.unlink()
    except OSError as exc:
        job_reports.log(folder,f"Промежуточный BAK сохранён в {shared}. Очистка не удалась: {exc}",level="ВНИМАНИЕ")
        job_reports.event(folder,"facts",sql_staging_cleanup="Требуется ручная очистка")
    else:
        job_reports.event(folder,"facts",sql_staging_cleanup="Промежуточный BAK удалён")
    return final


def shadow_backup(base, folder):
    path = Path(base["connection"])
    if base["kind"] != "file" or not path.is_absolute() or path.drive.startswith("\\\\"):
        raise ValueError("Для VSS нужна файловая база на локальном томе Windows.")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = Path(__file__).with_name("shadow.ps1")
    archive = folder / "snapshot.zip"
    if archive.exists():
        raise ValueError("Архив снимка этого задания уже существует.")
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        copy = Path(temp) / "1Cv8.1CD"
        job_control.check()
        # The VSS helper must run its finally block to delete the snapshot it created.
        with job_control.cleanup():
            run([str(powershell), "-NoProfile", "-NonInteractive", "-File", str(script),
                 "-DatabaseFile", str(path / copy.name), "-OutputFile", str(copy)])
        job_control.check()
        if not copy.is_file() or not copy.stat().st_size:
            raise ValueError("Не удалось прочитать файл базы из снимка VSS.")
        partial = Path(temp) / archive.name
        with zipfile.ZipFile(partial, "x", compression=zipfile.ZIP_DEFLATED) as z:
            job_control.zip_write(z,copy,copy.name)
        with zipfile.ZipFile(partial) as z:
            if job_control.zip_test(z) is not None:
                raise ValueError("Контрольная проверка снимка не прошла.")
        partial.rename(archive)
    return archive
