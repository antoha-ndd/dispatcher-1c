$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
$script:failure = 'unavailable'
$script:clusterStage = ''

function Property($object, [string]$name) {
    $value = [DispatcherConnector]::TypeOf($object).InvokeMember($name, [Reflection.BindingFlags]::GetProperty, $null, $object, @())
    [DispatcherConnector]::Track($value)
    ,$value
}

function Method($object, [string]$name, [object[]]$arguments = @()) {
    # COM needs the underlying object, not PowerShell's PSObject wrapper.
    for ($i = 0; $i -lt $arguments.Length; $i++) {
        if ($null -ne $arguments[$i]) {
            $arguments[$i] = $arguments[$i].PSObject.BaseObject
        }
    }
    $value = [DispatcherConnector]::TypeOf($object).InvokeMember($name, [Reflection.BindingFlags]::InvokeMethod, $null, $object, $arguments)
    [DispatcherConnector]::Track($value)
    ,$value
}

function Set-Property($object, [string]$name, $value) {
    if ($null -ne $value) { $value = $value.PSObject.BaseObject }
    [void][DispatcherConnector]::TypeOf($object).InvokeMember($name, [Reflection.BindingFlags]::SetProperty, $null, $object, (,$value))
}

function Start-Modification {
    $script:failure = 'uncertain'
    [Console]::Out.WriteLine('DISPATCHER_COM_WRITE')
    [Console]::Out.Flush()
}

function Exception-Message($err) {
    $ex = $err.Exception
    while ($ex.InnerException) { $ex = $ex.InnerException }
    $ex.Message
}

function Missing-DispatchMember($err) {
    $ex = $err.Exception
    while ($ex.InnerException) { $ex = $ex.InnerException }
    $ex -is [MissingMethodException] -or $ex.HResult -in @(-2147352573,-2147352570,-2147352562,-2147352561)
}

function Extension-List($manager) {
    $items = Method $manager 'Get'
    for ($i = 0; $i -lt [int](Method $items 'Count'); $i++) {
        Method $items 'Get' @($i)
    }
}

function Set-ExtensionsActive($manager, $extensions) {
    $targets = foreach ($expected in $request.extensions) {
        $matches = @($extensions | Where-Object { (Property $_ 'Name') -eq $expected.name })
        if ($matches.Count -ne 1 -or (Property $matches[0] 'Version') -ne $expected.version) {
            $script:failure = 'error'
            throw 'Состав или версия расширений изменились. Проверьте состояние базы.'
        }
        if ([bool](Property $matches[0] 'Active') -ne [bool]$request.active) { $matches[0] }
    }
    $written = $false
    foreach ($extension in $targets) {
        Set-Property $extension 'Active' ([bool]$request.active)
        Start-Modification
        try { [void](Method $extension 'Write') }
        catch {
            if (!$written -and (Exception-Message $_) -match '^(Предупреждение безопасности|Security warning)[\r\n]') {
                $script:failure = 'unavailable'
            }
            throw
        }
        $written = $true
    }
    $current = @(Extension-List $manager)
    foreach ($expected in $request.extensions) {
        $matches = @($current | Where-Object { (Property $_ 'Name') -eq $expected.name })
        if ($matches.Count -ne 1 -or [bool](Property $matches[0] 'Active') -ne [bool]$request.active) {
            throw 'Платформа не подтвердила состояние расширения после изменения.'
        }
    }
    return $true
}

function Metadata-Names($collection) {
    $count = Method $collection 'Count'
    for ($i = 0; $i -lt $count; $i++) {
        [string](Property (Method $collection 'Get' @($i)) 'Name')
    }
}

function Data-Groups {
    [ordered]@{
        'Справочник' = 'Catalogs'; 'Документ' = 'Documents'; 'РегистрСведений' = 'InformationRegisters'
        'РегистрНакопления' = 'AccumulationRegisters'; 'РегистрБухгалтерии' = 'AccountingRegisters'
        'РегистрРасчета' = 'CalculationRegisters'; 'ПланСчетов' = 'ChartsOfAccounts'
        'ПланВидовХарактеристик' = 'ChartsOfCharacteristicTypes'; 'ПланВидовРасчета' = 'ChartsOfCalculationTypes'
        'ПланОбмена' = 'ExchangePlans'; 'БизнесПроцесс' = 'BusinessProcesses'; 'Задача' = 'Tasks'
        'Последовательность' = 'Sequences'; 'Константа' = 'Constants'; 'Перечисление' = 'Enums'
    }
}

function Describe-Infobase($connection) {
    $metadata = Property $connection 'Metadata'
    $groups = Data-Groups
    $result = @{
        name = [string](Property $metadata 'Name'); version = [string](Property $metadata 'Version')
        vendor = [string](Property $metadata 'Vendor')
    }
    if ($request.source) {
        $category, $name = $request.source -split '\.', 2
        if (!$groups.Contains($category)) { throw 'Неизвестный вид объекта метаданных.' }
        $collection = Property $metadata $groups[$category]
        $count = Method $collection 'Count'
        $object = $null
        for ($i = 0; $i -lt $count; $i++) {
            $candidate = Method $collection 'Get' @($i)
            if ((Property $candidate 'Name') -eq $name) { $object = $candidate; break }
        }
        if (!$object) { throw 'Объект метаданных не найден.' }
        $result.source = $request.source
        $result.fields = @{}
        foreach ($member in @('StandardAttributes', 'Attributes', 'Dimensions', 'Resources', 'TabularSections',
                              'EnumValues', 'AddressingAttributes', 'AccountingFlags', 'Recalculations')) {
            try { $result.fields[$member] = @(Metadata-Names (Property $object $member)) }
            catch { if (Missing-DispatchMember $_) { continue }; throw }
        }
        if ($result.fields.TabularSections) {
            $result.tables = @{}
            $sections = Property $object 'TabularSections'
            foreach ($section in $result.fields.TabularSections) {
                $table = Method $sections 'Find' @($section)
                $result.tables[$section] = @(Metadata-Names (Property $table 'Attributes'))
            }
        }
        if ($category -eq 'РегистрСведений') {
            $result.independent = Test-MetadataOption $connection $object 'WriteMode' 'RegisterWriteMode' 'Independent'
            $result.periodic = !(Test-MetadataOption $connection $object 'InformationRegisterPeriodicity' 'InformationRegisterPeriodicity' 'Nonperiodical')
        }
        # A query with a false predicate includes the table's built-in fields without reading rows.
        try {
            $query = Method $connection 'NewObject' @('Query')
            Set-Property $query 'Text' ("SELECT * FROM " + $request.source + " WHERE FALSE")
            $result.columns = @(Metadata-Names (Property (Method $query 'Execute') 'Columns'))
        } catch {
            $result.columns_available = $false
        }
        return $result
    }
    $tables = New-Object 'System.Collections.Generic.List[string]'
    foreach ($category in $groups.Keys) {
        $collection = Property $metadata $groups[$category]
        $count = Method $collection 'Count'
        for ($i = 0; $i -lt $count; $i++) {
            $name = Property (Method $collection 'Get' @($i)) 'Name'
            $table = "$category.$name"
            if (!$table.StartsWith([string]$request.prefix, [StringComparison]::OrdinalIgnoreCase)) { continue }
            if ($tables.Count -eq 250) {
                $result.sources = $tables.ToArray()
                $result.truncated = $true
                return $result
            }
            $tables.Add($table)
        }
    }
    $result.sources = $tables.ToArray()
    $result.truncated = $false
    return $result
}

function Query-Cell($connection, $value) {
    if ($null -eq $value -or $value -is [DBNull]) { return $null }
    if ($value -is [datetime]) { return $value.ToString('yyyy-MM-ddTHH:mm:ss') }
    if ($value -is [string] -or $value -is [bool] -or $value -is [ValueType]) { return $value }
    try { return [string](Method $connection 'XMLString' @($value)) }
    catch { return @{ unsupported = $true } }
}

function Read-Query($connection) {
    $query = Method $connection 'NewObject' @('Query')
    Set-Property $query 'Text' ([string]$request.query)
    foreach ($item in $request.parameters) {
        [void](Method $query 'SetParameter' @([string]$item.name, (Data-Value $connection $item.value)))
    }
    $result = Method $query 'Execute'
    $columns = Property $result 'Columns'
    $count = Method $columns 'Count'
    if ($count -gt 128) { throw 'Запрос вернул больше 128 колонок. Укажите нужные поля.' }
    $names = @(Metadata-Names $columns)
    $selection = Method $result 'Select'
    $rows = New-Object 'System.Collections.Generic.List[object]'
    $truncated = $false
    $budget = 262144
    while (Method $selection 'Next') {
        if ($rows.Count -ge $request.limit) { $truncated = $true; break }
        $row = for ($i = 0; $i -lt $count; $i++) {
            $value = Query-Cell $connection (Method $selection 'Get' @($i))
            $budget -= 32 + $(if ($value -is [string]) { $value.Length })
            $value
        }
        if ($budget -lt 0) { $truncated = $true; break }
        $rows.Add(@($row))
    }
    return @{ columns = $names; rows = $rows.ToArray(); truncated = $truncated }
}

function Write-CatalogItem($connection) {
    $script:failure = 'error'
    $catalog = [string]$request.catalog
    $metadata = Method (Property (Property $connection 'Metadata') 'Catalogs') 'Find' @($catalog)
    if (!$metadata -or $metadata -is [DBNull]) { throw 'Справочник не найден.' }
    $manager = Property (Property $connection 'Catalogs') (Property $metadata 'Name')
    $uuid = Method $connection 'NewObject' @('UUID', [string]$request.item_id)
    $ref = Method $manager 'GetRef' @($uuid)
    $item = Method $ref 'GetObject'
    $exists = $null -ne $item -and $item -isnot [DBNull]
    if ($request.create) {
        if ($exists) { throw 'Элемент с этим UUID уже существует.' }
        $item = Method $manager 'CreateItem'
        [void](Method $item 'SetNewObjectRef' @($ref))
    } elseif (!$exists) {
        throw 'Элемент с этим UUID не найден.'
    }

    $attributes = Property $metadata 'Attributes'
    $written = @{}
    foreach ($field in $request.fields) {
        $name = switch -Regex ([string]$field.name) {
            '^(Description|Наименование)$' { 'Description'; break }
            '^(Code|Код)$' { 'Code'; break }
            default {
                $attribute = Method $attributes 'Find' @($field.name)
                if (!$attribute -or $attribute -is [DBNull]) { throw 'Реквизит справочника не найден.' }
                Property $attribute 'Name'
            }
        }
        if ($written.ContainsKey($name)) { throw 'Укажите каждый реквизит только один раз.' }
        Set-Property $item $name $field.value
        $written[$name] = $true
    }
    Start-Modification
    [void](Method $item 'Write')
    return @{ ok = $true; item_id = [string]$request.item_id; created = [bool]$request.create }
}

function Has-Value($value) {
    $null -ne $value -and $value -isnot [DBNull]
}

function Optional-Property($object, [string]$name) {
    try { Property $object $name } catch { if (!(Missing-DispatchMember $_)) { throw } }
}

function Test-MetadataOption($connection, $metadata, $field, $group, $option) {
    $properties = Property (Property $connection 'Metadata') 'ObjectProperties'
    (Property $metadata $field) -eq (Property (Property $properties $group) $option)
}

function Data-Target($connection, [string]$source) {
    $kind, $name = $source -split '\.', 2
    $group = (Data-Groups)[$kind]
    if (!$group) { throw 'Неизвестный вид объекта 1С.' }
    $metadata = Method (Property (Property $connection 'Metadata') $group) 'Find' @($name)
    if (!(Has-Value $metadata)) { throw "Объект метаданных $source не найден." }
    $manager = Property (Property $connection $group) (Property $metadata 'Name')
    return @{ kind=$kind; metadata=$metadata; manager=$manager }
}

function Data-Ref($connection, $manager, $id) {
    $uuid = Method $connection 'NewObject' @('UUID', [string]$id)
    Method $manager 'GetRef' @($uuid)
}

function Data-Value($connection, $value) {
    if ($value -is [string] -or $value -is [ValueType]) { return $value }
    if ($value.ref) {
        $target = Data-Target $connection $value.ref
        return (Data-Ref $connection $target.manager $value.id)
    }
    if ($value.enum) {
        $target = Data-Target $connection $value.enum
        $member = Method (Property $target.metadata 'EnumValues') 'Find' @($value.member)
        if (!(Has-Value $member)) { throw 'Значение перечисления не найдено.' }
        return (Property $target.manager (Property $member 'Name'))
    }
    if ($value.system) {
        $group, $member = $value.system -split '\.', 2
        return (Property (Property $connection $group) $member)
    }
    if ($value.date) {
        return [datetime]::ParseExact($value.date, 'yyyy-MM-ddTHH:mm:ss', [Globalization.CultureInfo]::InvariantCulture)
    }
    if ($value.uuid) { return (Method $connection 'NewObject' @('UUID', $value.uuid)) }
    if ($value.types) { return (Method $connection 'NewObject' @('TypeDescription', $value.types)) }
    throw 'Неизвестное значение 1С.'
}

# Include only writable data fields. Never expose arbitrary properties of the COM object.
function Data-Fields($metadata, $kind) {
    $names = @{}
    $members = @('Attributes')
    if ($kind -eq 'Задача') { $members += 'AddressingAttributes' }
    if ($kind -eq 'ПланСчетов') { $members += 'AccountingFlags' }
    if ($kind -like 'Регистр*' -or $kind -in @('Последовательность','Перерасчет')) {
        $members += @('Dimensions','Resources')
    }
    foreach ($member in $members) {
        $collection = Optional-Property $metadata $member
        if (!(Has-Value $collection)) { continue }
        foreach ($name in (Metadata-Names $collection)) {
            $names[$name] = $name
            if ($kind -eq 'РегистрБухгалтерии' -and $member -in @('Dimensions','Resources')) {
                $names[$name+'Дт'] = $names[$name+'Dr'] = $name+'Dr'
                $names[$name+'Кт'] = $names[$name+'Cr'] = $name+'Cr'
            }
        }
    }
    $standard = switch ($kind) {
        'Справочник' { 'Код Code','Наименование Description','Родитель Parent','Владелец Owner' }
        'Документ' { 'Дата Date','Номер Number' }
        'ПланВидовХарактеристик' { 'Код Code','Наименование Description','Родитель Parent','ТипЗначения ValueType' }
        'ПланСчетов' { 'Код Code','Наименование Description','Родитель Parent','Порядок Order','Вид Type','Забалансовый OffBalance' }
        'ПланВидовРасчета' { 'Код Code','Наименование Description','ПериодДействияБазовый ActionPeriodIsBasic' }
        'ПланОбмена' { 'Код Code','Наименование Description' }
        'БизнесПроцесс' { 'Дата Date','Номер Number','ВедущаяЗадача HeadTask' }
        'Задача' { 'Дата Date','Номер Number','Наименование Description','БизнесПроцесс BusinessProcess' }
        'РегистрСведений' { 'Период Period','Активность Active' }
        'РегистрНакопления' { 'Период Period','Активность Active','ВидДвижения RecordType' }
        'РегистрБухгалтерии' {
            'Период Period','Активность Active','ВидДвижения RecordType','Счет Account',
            'СчетДт AccountDr','СчетКт AccountCr','УточнениеПериода PeriodAdjustment'
        }
        'РегистрРасчета' {
            'Активность Active','ВидРасчета CalculationType','Сторно ReversingEntry','ПериодРегистрации RegistrationPeriod',
            'ПериодДействияНачало BegOfActionPeriod','ПериодДействияКонец EndOfActionPeriod',
            'БазовыйПериодНачало BegOfBasePeriod','БазовыйПериодКонец EndOfBasePeriod'
        }
        'Последовательность' { 'Период Period' }
        'Перерасчет' { 'ВидРасчета CalculationType' }
    }
    foreach ($pair in $standard) {
        $ru, $en = $pair.Split(' ')
        $names[$ru] = $names[$en] = $en
    }
    return $names
}

function Set-DataFields($connection, $item, $names, $fields) {
    $written = @{}
    foreach ($field in $fields) {
        $name = $names[$field.name]
        if (!$name) { throw "Недоступный реквизит 1С: $($field.name)." }
        if ($written.ContainsKey($name)) { throw "Повтор реквизита 1С: $name." }
        Set-Property $item $name (Data-Value $connection $field.value)
        $written[$name] = $true
    }
    return $written
}

function Write-DataObject($connection, $target) {
    $methods = @{
        'Справочник'='CreateItem'; 'Документ'='CreateDocument'; 'ПланСчетов'='CreateAccount'
        'ПланВидовХарактеристик'='CreateItem'; 'ПланВидовРасчета'='CreateCalculationType'
        'ПланОбмена'='CreateNode'; 'БизнесПроцесс'='CreateBusinessProcess'; 'Задача'='CreateTask'
    }
    $ref = Data-Ref $connection $target.manager $request.item_id
    $item = Method $ref 'GetObject'
    if ($request.create) {
        if (Has-Value $item) { throw 'Объект с этим UUID уже существует.' }
        $method = if ($request.folder) { 'CreateFolder' } else { $methods[$target.kind] }
        $item = Method $target.manager $method
        [void](Method $item 'SetNewObjectRef' @($ref))
    } elseif (!(Has-Value $item)) { throw 'Объект с этим UUID не найден.' }
    if ($target.kind -eq 'Документ' -and (Property $item 'Posted')) {
        throw 'Документ проведён. Перед изменением отмените проведение.'
    }
    $names = Data-Fields $target.metadata $target.kind
    [void](Set-DataFields $connection $item $names $request.fields)
    foreach ($section in $request.tables) {
        $metadata = Method (Property $target.metadata 'TabularSections') 'Find' @($section.name)
        if (!(Has-Value $metadata)) { throw "Табличная часть $($section.name) не найдена." }
        $table = Property $item (Property $metadata 'Name')
        $columns = Data-Fields $metadata 'ТабличнаяЧасть'
        [void](Method $table 'Clear')
        foreach ($row in $section.rows) {
            [void](Set-DataFields $connection (Method $table 'Add') $columns $row.fields)
        }
    }
    Start-Modification
    [void](Method $item 'Write')
    $result = @{ ok=$true; source=$request.source; item_id=$request.item_id; created=$request.create }
    if ($target.kind -eq 'Документ') { $result.posted = [bool](Property $item 'Posted') }
    return $result
}

function Set-DocumentPosting($connection, $target) {
    if ($target.kind -ne 'Документ') { throw 'Ожидается документ.' }
    $ref = Data-Ref $connection $target.manager $request.item_id
    $item = Method $ref 'GetObject'
    if (!(Has-Value $item)) { throw 'Документ с этим UUID не найден.' }
    $post = $request.operation -eq 'mcp_post_document'
    if ($post -and (Property $item 'DeletionMark')) { throw 'Документ помечен на удаление.' }
    $result = @{ ok=$true; source=$request.source; item_id=$request.item_id; posted=$post; changed=$false }
    if ([bool](Property $item 'Posted') -eq $post) { return $result }

    $modes = Property $connection 'РежимЗаписиДокумента'
    if ($post) {
        $posting = Property $connection 'РежимПроведенияДокумента'
        $mode = switch ($request.posting_mode) {
            'non_operational' { Property $posting 'Неоперативный' }
            'operational'     { Property $posting 'Оперативный' }
            default { throw 'Неизвестный режим проведения.' }
        }
        $writeArgs = @((Property $modes 'Проведение'), $mode)
    } else {
        $writeArgs = @((Property $modes 'ОтменаПроведения'))
    }
    Start-Modification
    [void](Method $item 'Write' $writeArgs)
    $stored = Method $ref 'GetObject'
    if (!(Has-Value $stored) -or [bool](Property $stored 'Posted') -ne $post) {
        throw 'Не удалось подтвердить состояние проведения документа.'
    }
    $result.changed = $true
    return $result
}

function Write-DataRecords($connection, $target) {
    $metadata = $target.metadata
    $manager = $target.manager
    $kind = $target.kind
    $filterName = 'Recorder'
    if ($request.recalculation) {
        $metadata = Method (Property $metadata 'Recalculations') 'Find' @($request.recalculation)
        if (!(Has-Value $metadata)) { throw 'Перерасчёт не найден.' }
        $manager = Property (Property $manager 'Recalculations') (Property $metadata 'Name')
        $filterName = 'RecalculationObject'
        $kind = 'Перерасчет'
    }
    $independent = $kind -eq 'РегистрСведений' -and
        (Test-MetadataOption $connection $metadata 'WriteMode' 'RegisterWriteMode' 'Independent')
    if ($independent -eq [bool]$request.recorder) { throw 'Проверьте режим записи регистра и регистратор.' }
    $names = Data-Fields $metadata $kind
    if ($request.mode -eq 'upsert') {
        if (!$independent) { throw 'Нужен независимый регистр сведений.' }
        $record = Method $manager 'CreateRecordManager'
        $written = Set-DataFields $connection $record $names $request.rows[0].fields
        $keys = @(Metadata-Names (Property $metadata 'Dimensions'))
        if (!(Test-MetadataOption $connection $metadata 'InformationRegisterPeriodicity' 'InformationRegisterPeriodicity' 'Nonperiodical')) {
            $keys += 'Period'
        }
        foreach ($key in $keys) {
            if (!$written.ContainsKey($key)) { throw "Пропущено поле ключа: $key." }
        }
        Start-Modification
        [void](Method $record 'Write' @($true))
    } else {
        $records = Method $manager 'CreateRecordSet'
        $replace = $request.mode -eq 'replace'
        if ($request.recorder) {
            $ref = Data-Value $connection $request.recorder
            if (!(Has-Value (Method $ref 'GetObject'))) { throw 'Документ-регистратор не найден.' }
            $filter = Property (Property $records 'Filter') $filterName
            [void](Method $filter 'Set' @($ref))
        } elseif ($replace) { throw 'Замена записей без отбора запрещена.' }
        foreach ($row in $request.rows) {
            $record = Method $records 'Add'
            if ($request.recorder) { Set-Property $record $filterName $ref }
            [void](Set-DataFields $connection $record $names $row.fields)
        }
        Start-Modification
        [void](Method $records 'Write' @($replace))
    }
    return @{ ok=$true; source=$request.source; mode=$request.mode; count=$request.rows.Count }
}

function Write-Data($connection) {
    $script:failure = 'error'
    $target = Data-Target $connection $request.source
    switch ($request.operation) {
        { $_ -in @('mcp_write_infobase_object','mcp_create_document','mcp_update_document','mcp_write_tabular_section') } {
            return (Write-DataObject $connection $target)
        }
        { $_ -in @('mcp_post_document','mcp_unpost_document') } { return (Set-DocumentPosting $connection $target) }
        'mcp_write_register_records' { return (Write-DataRecords $connection $target) }
        'mcp_set_infobase_constant' {
            $value = Data-Value $connection $request.value
            Start-Modification
            [void](Method $target.manager 'Set' @($value))
            return @{ ok=$true; source=$request.source }
        }
    }
}

function User-Id($connection, $user) {
    [string](Method $connection 'XMLString' @((Property $user 'UUID')))
}

function User-AuthMethods {
    [ordered]@{
        standard = 'StandardAuthentication'; os = 'OSAuthentication'; openid = 'OpenIDAuthentication'
        openid_connect = 'OpenIDConnectAuthentication'; access_token = 'AccessTokenAuthentication'
        qr_code = 'QRCodeAuthentication'; email = 'EmailAuthentication'
    }
}

function User-Methods($user) {
    foreach ($pair in (User-AuthMethods).GetEnumerator()) {
        if (Optional-Property $user $pair.Value) { $pair.Key }
    }
}

function Read-User($connection, $user, $current, [bool]$details) {
    $id = User-Id $connection $user
    $methods = @(User-Methods $user)
    $item = @{
        user_id = $id; current = $id -eq $current
        name = [string](Property $user 'Name'); full_name = [string](Property $user 'FullName')
        show_in_list = [bool](Property $user 'ShowInList'); active = $methods.Count -gt 0
    }
    if ($details) {
        $item.methods = $methods
        $item.roles = @(foreach ($role in (Property $user 'Roles')) { [string](Property $role 'Name') })
        $item.administrator = [bool](Method $connection 'AccessRight' @('Administration',(Property $connection 'Metadata'),$user))
    }
    return $item
}

function List-Users($connection, $manager, $current) {
    $users = Method $manager 'GetUsers'
    $count = [int](Method $users 'Count')
    $seen = 0
    $items = @(
        for ($i = 0; $i -lt $count; $i++) {
            $user = Method $users 'Get' @($i)
            if ($request.prefix -and
                !([string](Property $user 'Name')).StartsWith($request.prefix, [StringComparison]::OrdinalIgnoreCase) -and
                !([string](Property $user 'FullName')).StartsWith($request.prefix, [StringComparison]::OrdinalIgnoreCase)) { continue }
            $seen++
            if ($seen -gt $request.offset + $request.limit) { break }
            if ($seen -gt $request.offset) { Read-User $connection $user $current $false }
        }
    )
    return @{ items = $items; offset = $request.offset; truncated = $seen -gt $request.offset + $request.limit }
}

function Set-UserMethods($user, $methods) {
    foreach ($pair in (User-AuthMethods).GetEnumerator()) {
        $enabled = $pair.Key -in $methods
        $before = Optional-Property $user $pair.Value
        if (!(Has-Value $before)) {
            if ($enabled) { throw 'Платформа не поддерживает указанный способ аутентификации.' }
            continue
        }
        if ($enabled -eq [bool]$before) { continue }
        if ($enabled -and $pair.Key -eq 'standard' -and !(Property $user 'PasswordIsSet')) {
            throw 'Перед включением стандартной аутентификации задайте пароль пользователя ИБ.'
        }
        if ($enabled -and $pair.Key -eq 'os' -and !(Property $user 'OSUser')) {
            throw 'Для этого пользователя не задана учётная запись ОС.'
        }
        Set-Property $user $pair.Value $enabled
    }
}

function Manage-Users($connection) {
    $script:failure = 'error'
    $manager = Property $connection 'InfoBaseUsers'
    $current = User-Id $connection (Method $manager 'CurrentUser')
    if ($request.operation -eq 'mcp_list_infobase_users') { return (List-Users $connection $manager $current) }
    $metadata = Property $connection 'Metadata'
    $create = $request.operation -eq 'mcp_create_infobase_user'
    if ($create) {
        $first = [int](Method (Method $manager 'GetUsers') 'Count') -eq 0
        if ($first -ne [bool]$request.first_user) {
            throw 'Сверьте список пользователей. Только создание первого администратора требует first_user=true.'
        }
        $user = Method $manager 'CreateUser'
    } else {
        $uuid = Method $connection 'NewObject' @('UUID', [string]$request.user_id)
        $user = Method $manager 'FindByUUID' @($uuid)
        if (!(Has-Value $user)) { throw 'Пользователь ИБ с таким UUID не найден.' }
        if ($request.operation -eq 'mcp_get_infobase_user') { return (Read-User $connection $user $current $true) }
        if (![string]::Equals((Property $user 'Name'), $request.expected_name, [StringComparison]::Ordinal)) {
            throw 'Имя пользователя изменилось. Перечитайте пользователя ИБ перед изменением.'
        }
        if ($request.user_id -eq $current) {
            throw 'Изменять текущую учётную запись соединения нельзя. Подключитесь от другого администратора.'
        }
        # Require a separate, persisted administrator able to sign in, regardless of role names.
        $admin = Method $manager 'FindByUUID' @((Property (Method $manager 'CurrentUser') 'UUID'))
        if (!(Has-Value $admin) -or !(Method $connection 'AccessRight' @('Administration',$metadata,$admin)) -or
            !(User-Methods $admin)) { throw 'Не удалось подтвердить независимый доступ администратора ИБ.' }
        if ($request.operation -eq 'mcp_delete_infobase_user') {
            Start-Modification
            [void](Method $user 'Delete')
            if (Has-Value (Method $manager 'FindByUUID' @($uuid))) { throw 'Удаление пользователя ИБ не подтверждено.' }
            return @{ ok = $true; deleted = $true; user_id = $request.user_id }
        }
    }
    if ($request.name) {
        $existing = Method $manager 'FindByName' @([string]$request.name)
        if ((Has-Value $existing) -and ($create -or (User-Id $connection $existing) -ne $request.user_id)) {
            throw 'Пользователь ИБ с таким именем уже существует.'
        }
        Set-Property $user 'Name' $request.name
    }
    if ($null -ne $request.full_name) { Set-Property $user 'FullName' $request.full_name }
    if ($null -ne $request.show_in_list) { Set-Property $user 'ShowInList' $request.show_in_list }
    if ($null -ne $request.roles) {
        $roles = Property $user 'Roles'
        $collection = Property $metadata 'Roles'
        [void](Method $roles 'Clear')
        foreach ($name in $request.roles) {
            $role = Method $collection 'Find' @($name)
            if (!(Has-Value $role)) { throw "Роль конфигурации не найдена: $name" }
            [void](Method $roles 'Add' @($role))
        }
    }
    if ($create) {
        Set-Property $user 'StandardAuthentication' $true
        if ($first -and (!(Method $connection 'AccessRight' @('Administration',$metadata,$user)) -or
                         !(Method $connection 'AccessRight' @('ExternalConnection',$metadata,$user)))) {
            throw 'Первому пользователю нужны права администрирования и внешнего соединения.'
        }
    }
    if ($request.operation -eq 'mcp_set_infobase_user_active') {
        $previous = @(User-Methods $user)
        Set-UserMethods $user $request.methods
    }
    if ($request.new_password) {
        try { Set-Property $user 'Password' $request.new_password }
        catch { throw 'Платформа отклонила новый пароль. Проверьте парольную политику ИБ.' }
    }
    Start-Modification
    try { [void](Method $user 'Write') }
    catch {
        if ($request.new_password) { throw 'Запись пользователя с паролем не подтверждена. Проверьте пользователя и парольную политику ИБ.' }
        throw
    }
    $saved = Method $manager 'FindByUUID' @((Property $user 'UUID'))
    if (!(Has-Value $saved)) { throw 'Платформа не подтвердила запись пользователя ИБ.' }
    $item = Read-User $connection $saved $current $true
    if ((!$create -and $item.user_id -ne $request.user_id) -or
        ($request.name -and $request.name -cne $item.name) -or
        ($null -ne $request.full_name -and $request.full_name -cne $item.full_name) -or
        ($null -ne $request.show_in_list -and $request.show_in_list -ne $item.show_in_list) -or
        ($null -ne $request.roles -and (($request.roles | Sort-Object) -join ',') -ne (($item.roles | Sort-Object) -join ',')) -or
        ($request.new_password -and !(Property $saved 'PasswordIsSet')) -or
        ($create -and 'standard' -notin $item.methods) -or
        ($null -ne $request.active -and (($request.methods | Sort-Object) -join ',') -ne (($item.methods | Sort-Object) -join ','))) {
        throw 'Сохранённые свойства отличаются от запроса. Перечитайте пользователя ИБ.'
    }
    if ($null -ne $request.active) { $item.previous_methods = $previous }
    $item.ok = $true
    return $item
}

function Schedule-Fields {
    [ordered]@{
        begin_date='BeginDate'; end_date='EndDate'; begin_time='BeginTime'; end_time='EndTime'
        completion_time='CompletionTime'; repeat_days='DaysRepeatPeriod'; repeat_weeks='WeeksPeriod'
        repeat_seconds='RepeatPeriodInDay'; pause_seconds='RepeatPause'; completion_interval='CompletionInterval'
        day_in_month='DayInMonth'; weekday_in_month='WeekDayInMonth'; weekdays='WeekDays'; months='Months'
    }
}

function Read-Schedule($schedule, [bool]$includeDetails = $true) {
    if (!(Has-Value $schedule)) { return $null }
    $result = @{}
    foreach ($field in (Schedule-Fields).GetEnumerator()) {
        $value = Property $schedule $field.Value
        $result[$field.Key] = switch -Regex ($field.Key) {
            '_date$' {
                if ($value -is [datetime] -and $value.Year -gt 100) { $value.ToString('yyyy-MM-dd') } else { $null }
            }
            '_time$' { if ($value -is [datetime]) { $value.ToString('HH:mm:ss') } }
            '^(weekdays|months)$' {
                ,@(for ($i=0; $i -lt (Method $value 'Count'); $i++) { [int](Method $value 'Get' @($i)) })
            }
            default { [int]$value }
        }
    }
    if ($includeDetails) {
        $details = Property $schedule 'DetailedDailySchedules'
        $result.daily_schedules = @(for ($i=0; $i -lt (Method $details 'Count'); $i++) {
            Read-Schedule (Method $details 'Get' @($i)) $false
        })
    }
    return $result
}

function Read-BackgroundJob($connection, $job, [bool]$includeScheduledId = $true) {
    if (!(Has-Value $job)) { return $null }
    $errorInfo = Property $job 'ErrorInfo'
    $details = ''
    if (Has-Value $errorInfo) { $details = [string](Property $errorInfo 'Description') }
    $result = @{
        id = [string](Method $connection 'XMLString' @((Property $job 'UUID')))
        name = [string](Property $job 'Description')
        method = [string](Property $job 'MethodName')
        state = [string](Method $connection 'String' (,(Property $job 'State')))
        begin = Query-Cell $connection (Property $job 'Begin')
        end = Query-Cell $connection (Property $job 'End')
        error = $details.Substring(0, [Math]::Min(2000,$details.Length))
    }
    if ($includeScheduledId) {
        $scheduled = Property $job 'ScheduledJob'
        if (Has-Value $scheduled) {
            $result.scheduled_job_id = [string](Method $connection 'XMLString' @((Property $scheduled 'UUID')))
        }
    }
    return $result
}

function Read-ScheduledJob($connection, $job) {
    $metadata = Property $job 'Metadata'
    return @{
        id = [string](Method $connection 'XMLString' @((Property $job 'UUID')))
        name = [string](Property $job 'Description')
        metadata = [string](Property $metadata 'Name')
        method = [string](Property $metadata 'MethodName')
        enabled = [bool](Property $job 'Use')
        user = [string](Property $job 'UserName')
        schedule = Read-Schedule (Property $job 'Schedule')
        last_job = Read-BackgroundJob $connection (Property $job 'LastJob') $false
    }
}

function List-ScheduledJobs($connection) {
    $bsp = Optional-Property $connection 'РегламентныеЗаданияСервер'
    if (Has-Value $bsp) {
        $items = Method $bsp 'НайтиЗадания' (,(Method $connection 'NewObject' @('Structure')))
        $blocked = [bool](Method $bsp 'РаботаСВнешнимиРесурсамиЗаблокирована')
    } else {
        $items = Method (Property $connection 'ScheduledJobs') 'GetScheduledJobs'
        $blocked = $null
    }
    $definitions = Property (Property $connection 'Metadata') 'ScheduledJobs'
    $limit = [int]$request.limit
    $matched = 0
    $records = @(for ($i=0; $i -lt (Method $items 'Count'); $i++) {
        $job = Method $items 'Get' @($i)
        $metadata = Property $job 'Metadata'
        if (([string](Property $job 'Description')).IndexOf($request.name,[StringComparison]::OrdinalIgnoreCase) -ge 0 -or
            ([string](Property $metadata 'Name')).IndexOf($request.name,[StringComparison]::OrdinalIgnoreCase) -ge 0 -or
            ([string](Property $metadata 'Synonym')).IndexOf($request.name,[StringComparison]::OrdinalIgnoreCase) -ge 0) {
            Read-ScheduledJob $connection $job
            if ((++$matched) -gt $limit) { break }
        }
    })
    $matched = 0
    $metadataRows = @(for ($i=0; $i -lt (Method $definitions 'Count'); $i++) {
        $metadata = Method $definitions 'Get' @($i)
        $name = [string](Property $metadata 'Name')
        $synonym = [string](Property $metadata 'Synonym')
        if ($name.IndexOf($request.name,[StringComparison]::OrdinalIgnoreCase) -ge 0 -or
            $synonym.IndexOf($request.name,[StringComparison]::OrdinalIgnoreCase) -ge 0) {
            @{ metadata=$name; name=$synonym; method=[string](Property $metadata 'MethodName');
               predefined=[bool](Property $metadata 'Predefined') }
            if ((++$matched) -gt $limit) { break }
        }
    })
    return @{
        items=@($records | Select-Object -First $limit); truncated=$records.Count -gt $limit
        definitions=@($metadataRows | Select-Object -First $limit); definitions_truncated=$metadataRows.Count -gt $limit
        external_resources_blocked=$blocked
    }
}

function Find-ScheduledJob($connection) {
    $uuid = Method $connection 'NewObject' @('UUID', [string]$request.scheduled_job_id)
    $job = Method (Property $connection 'ScheduledJobs') 'FindByUUID' @($uuid)
    if (!(Has-Value $job)) { throw 'Экземпляр регламентного задания с этим UUID не найден.' }
    ,$job
}

function List-BackgroundJobs($connection) {
    $manager = Property $connection 'BackgroundJobs'
    if ($request.background_job_id) {
        $uuid = Method $connection 'NewObject' @('UUID', [string]$request.background_job_id)
        $job = Method $manager 'FindByUUID' @($uuid)
        return @{ items=@(if (Has-Value $job) { Read-BackgroundJob $connection $job }); truncated=$false }
    }
    $filter = Method $connection 'NewObject' @('Structure')
    if ($request.scheduled_job_id) {
        $job = Find-ScheduledJob $connection
        $methodName = [string](Property (Property $job 'Metadata') 'MethodName')
        [void](Method $filter 'Insert' @('MethodName',$methodName))
    }
    $items = Method $manager 'GetBackgroundJobs' (,$filter)
    $matches = @(for ($i=0; $i -lt (Method $items 'Count'); $i++) {
        $job = Method $items 'Get' @($i)
        if ($request.scheduled_job_id) {
            $scheduled = Property $job 'ScheduledJob'
            $key = [string](Property $job 'Key')
            if ($key -ne $request.scheduled_job_id -and (!(Has-Value $scheduled) -or
                (Method $connection 'XMLString' @((Property $scheduled 'UUID'))) -ne $request.scheduled_job_id)) { continue }
        }
        @{ job = $job; begin = Property $job 'Begin' }
    })
    $limit = [int]$request.limit
    $records = @($matches | Sort-Object { $_.begin } -Descending | Select-Object -First $limit | ForEach-Object {
        Read-BackgroundJob $connection $_.job
    })
    return @{ items=$records; truncated=$matches.Count -gt $limit }
}

function Read-EventLog($connection) {
    $eventFilter = Method $connection 'NewObject' @('Structure')
    [void](Method $eventFilter 'Insert' @('StartDate',[datetime]$request.start))
    [void](Method $eventFilter 'Insert' @('EndDate',[datetime]$request.end))
    if ($request.event) { [void](Method $eventFilter 'Insert' @('Event',[string]$request.event)) }
    if ($request.level) {
        $levelName = @{ error='Ошибка'; warning='Предупреждение'; information='Информация'; note='Примечание' }[$request.level]
        $level = Property (Property $connection 'EventLogLevel') $levelName
        [void](Method $eventFilter 'Insert' @('Level',$level))
    }
    $rows = Method $connection 'NewObject' @('ValueTable')
    $limit = [int]$request.limit
    [void](Method $connection 'UnloadEventLog' @($rows,$eventFilter,'Date,Level,Event,Comment,DataPresentation',$null,($limit+1)))
    $count = [int](Method $rows 'Count')
    $names = @(Metadata-Names (Property $rows 'Columns'))
    $columns = if ($names -contains 'Дата') {
        @{ date='Дата'; level='Уровень'; event='Событие'; comment='Комментарий'; presentation='ПредставлениеДанных' }
    } else {
        @{ date='Date'; level='Level'; event='Event'; comment='Comment'; presentation='DataPresentation' }
    }
    $result = @(for ($i=0; $i -lt $count; $i++) {
        $row = Method $rows 'Get' @($i)
        $comment = [string](Property $row $columns.comment)
        $presentation = [string](Property $row $columns.presentation)
        @{
            date = Query-Cell $connection (Property $row $columns.date)
            level = [string](Method $connection 'String' (,(Property $row $columns.level)))
            event = [string](Property $row $columns.event)
            comment = $comment.Substring(0,[Math]::Min(2000,$comment.Length))
            data_presentation = $presentation.Substring(0,[Math]::Min(500,$presentation.Length))
        }
    })
    return @{ items=@($result | Sort-Object { $_.date } -Descending | Select-Object -First $limit); truncated=$count -gt $limit }
}

function Update-ScheduledJob($connection) {
    $job = Find-ScheduledJob $connection
    $bsp = Optional-Property $connection 'РегламентныеЗаданияСервер'
    $settings = Method $connection 'NewObject' @('Structure')
    if ($request.PSObject.Properties.Name -contains 'enabled') {
        [void](Method $settings 'Insert' @('Использование',[bool]$request.enabled))
        if (!(Has-Value $bsp)) { Set-Property $job 'Use' ([bool]$request.enabled) }
    }
    if ($request.schedule) {
        $schedule = Property $job 'Schedule'
        if (!(Has-Value $schedule)) { $schedule = Method $connection 'NewObject' @('JobSchedule') }
        $fields = Schedule-Fields
        foreach ($item in $request.schedule.PSObject.Properties) {
            $value = $item.Value
            switch -Regex ($item.Name) {
                '_date$' { $value = [datetime]$value }
                '_time$' { $value = [datetime]("1899-12-30T" + $value) }
                '^(weekdays|months)$' {
                    $value = Method $connection 'NewObject' @('Array')
                    foreach ($number in $item.Value) { [void](Method $value 'Add' @([int]$number)) }
                }
            }
            Set-Property $schedule $fields[$item.Name] $value
        }
        [void](Method $settings 'Insert' @('Расписание',$schedule))
        if (!(Has-Value $bsp)) { Set-Property $job 'Schedule' $schedule }
    }
    Start-Modification
    if (Has-Value $bsp) {
        [void](Method $bsp 'ИзменитьЗадание' @([string]$request.scheduled_job_id,$settings))
    } else {
        [void](Method $job 'Write')
    }
    return @{ job = Read-ScheduledJob $connection (Find-ScheduledJob $connection) }
}

function Run-ScheduledJob($connection) {
    $job = Find-ScheduledJob $connection
    $bsp = Optional-Property $connection 'РегламентныеЗаданияСлужебный'
    $identifier = [string]$request.scheduled_job_id
    if (Has-Value $bsp) {
        Start-Modification
        $result = Method $bsp 'ВыполнитьРегламентноеЗаданиеВручную' @($identifier)
        return @{
            scheduled_job_id=$identifier; started=[bool](Property $result 'ЗапускВыполнен')
            background_job_id=Query-Cell $connection (Property $result 'ИдентификаторФоновогоЗадания')
            begin=Query-Cell $connection (Property $result 'МоментЗапуска')
        }
    }
    $manager = Property $connection 'BackgroundJobs'
    $methodName = [string](Property (Property $job 'Metadata') 'MethodName')
    $filter = Method $connection 'NewObject' @('Structure')
    [void](Method $filter 'Insert' @('MethodName',$methodName))
    [void](Method $filter 'Insert' @('State',(Property (Property $connection 'BackgroundJobState') 'Active')))
    $active = Method $manager 'GetBackgroundJobs' (,$filter)
    for ($i=0; $i -lt (Method $active 'Count'); $i++) {
        $background = Method $active 'Get' @($i)
        $key = [string](Property $background 'Key')
        $scheduled = Property $background 'ScheduledJob'
        if ($key -eq $identifier -or ((Has-Value $scheduled) -and
            (Method $connection 'XMLString' @((Property $scheduled 'UUID'))) -eq $identifier)) {
            return @{ scheduled_job_id=$identifier; started=$false
                      background_job_id=[string](Method $connection 'XMLString' @((Property $background 'UUID')))
                      begin=Query-Cell $connection (Property $background 'Begin') }
        }
    }
    $parameters = Property $job 'Parameters'
    $description = [string](Property $job 'Description')
    Start-Modification
    $background = Method $manager 'Execute' @($methodName,$parameters,$identifier,$description)
    return @{ scheduled_job_id=$identifier; started=$true
              background_job_id=[string](Method $connection 'XMLString' @((Property $background 'UUID')))
              begin=Query-Cell $connection (Property $background 'Begin') }
}

function Get-BspStatus($module) {
    $required = Method $module 'НеобходимоОбновлениеИнформационнойБазы'
    $deferred = $null
    if ($required -is [bool] -and !$required) {
        try { $deferred = Method $module 'ОтложенноеОбновлениеЗавершено' }
        catch { if (!(Missing-DispatchMember $_)) { throw } }
    }
    return @{ update_required=$required; deferred_complete=$deferred }
}

function Update-Bsp($connection) {
    $metadata = Property $connection 'Metadata'
    $version = [string](Property $metadata 'Version')
    if (!$version -or ($request.expected_version -and $version -ne $request.expected_version)) {
        $script:failure = 'error'
        throw "Версия конфигурации БД для запуска БСП не совпадает с ожидаемой ($version / $($request.expected_version))."
    }

    $module = Property $connection 'ОбновлениеИнформационнойБазы'
    $runner = Property $connection 'ОбновлениеИнформационнойБазыВызовСервера'
    $configuration = Property $connection 'ОбновлениеКонфигурации'
    $service = Property $connection 'ОбновлениеИнформационнойБазыСлужебный'
    if (!$module -or !$runner -or !$configuration -or !$service) {
        throw 'Штатный сценарий обновления БСП недоступен во внешнем соединении.'
    }
    $allowed = Method $configuration 'ЕстьПраваНаУстановкуОбновления'
    if ($allowed -isnot [bool] -or !$allowed) {
        $script:failure = 'error'
        throw 'Пользователь 1С не имеет права завершать обновление конфигурации.'
    }

    # Check that confirmation can be verified before starting a modifying call.
    $confirmationRequired = Method $service 'ТребуетсяПроверитьЛегальностьПолученияОбновления'
    if ($confirmationRequired -isnot [bool]) {
        throw 'БСП не вернула состояние подтверждения получения обновления.'
    }
    Start-Modification
    $result = Method $runner 'ВыполнитьОбновлениеИнформационнойБазы' @([bool]$request.server_database)
    if ($result -cnotin @('Успешно','НеТребуется')) {
        throw "БСП не завершила обновление данных. Результат: $result."
    }
    $state = Get-BspStatus $module
    if ($state.update_required -isnot [bool] -or $state.update_required -or
        $state.deferred_complete -isnot [bool] -or !$state.deferred_complete) {
        throw 'БСП не подтвердила завершение основных и отложенных обработчиков.'
    }

    $confirmationRequired = Method $service 'ТребуетсяПроверитьЛегальностьПолученияОбновления'
    if ($confirmationRequired -isnot [bool]) {
        throw 'БСП не вернула состояние подтверждения после выполнения обработчиков.'
    }
    if ($confirmationRequired) {
        [void](Method $configuration 'ЗавершитьОбновление' @($true,'',[string]$request.admin_name))
        $verification = Method $service 'ТребуетсяПроверитьЛегальностьПолученияОбновления'
        if ($verification -isnot [bool] -or $verification) {
            throw 'После завершения обновления БСП по-прежнему требует подтверждения.'
        }
    }
    return @{ version=$version; update_result=$result; confirmation_written=$confirmationRequired
              update_required=$false; deferred_complete=$true; confirmation_required=$false }
}

function Run-Infobase($connector) {
    $script:failure = 'connect'
    $connection = Method $connector 'Connect' @([string]$request.connection)
    $script:failure = 'unavailable'
    if (!$connection) { throw 'Платформа не открыла COM-соединение.' }
    switch ($request.operation) {
        'ping' { return $true }
        'mcp_describe' { $script:failure = 'error'; return (Describe-Infobase $connection) }
        'mcp_query' { $script:failure = 'error'; return (Read-Query $connection) }
        { $_ -in @('mcp_list_infobase_users','mcp_get_infobase_user','mcp_create_infobase_user',
                   'mcp_update_infobase_user','mcp_set_infobase_user_active','mcp_set_infobase_user_password',
                   'mcp_delete_infobase_user') } { return (Manage-Users $connection) }
        'mcp_write_catalog' { return (Write-CatalogItem $connection) }
        { $_ -in @('mcp_write_infobase_object','mcp_write_register_records','mcp_set_infobase_constant',
                   'mcp_create_document','mcp_update_document','mcp_write_tabular_section','mcp_post_document','mcp_unpost_document') } {
            return (Write-Data $connection)
        }
        'list_infobase_scheduled_jobs' { $script:failure = 'error'; return (List-ScheduledJobs $connection) }
        'list_infobase_background_jobs' { $script:failure = 'error'; return (List-BackgroundJobs $connection) }
        'read_infobase_event_log' { $script:failure = 'error'; return (Read-EventLog $connection) }
        'bsp_status' {
            $module = Property $connection 'ОбновлениеИнформационнойБазы'
            if (!$module) { throw 'Программный интерфейс БСП недоступен во внешнем соединении.' }
            return (Get-BspStatus $module)
        }
        'bsp_update' { return (Update-Bsp $connection) }
        'update_infobase_scheduled_job' { $script:failure = 'error'; return (Update-ScheduledJob $connection) }
        'run_infobase_scheduled_job' { $script:failure = 'error'; return (Run-ScheduledJob $connection) }
        'pending' { return [bool](Method $connection 'ConfigurationChanged') }
        'metadata' {
            $metadata = Property $connection 'Metadata'
            $result = @{
                Name = [string](Property $metadata 'Name')
                Version = [string](Property $metadata 'Version')
                Vendor = [string](Property $metadata 'Vendor')
            }
            if ($request.include_pending) { $result.Changed = [bool](Method $connection 'ConfigurationChanged') }
            if (!$result.Name -or !$result.Version) { throw 'COM не вернул имя или применённую версию конфигурации.' }
            return $result
        }
        'application_procedure' {
            $module = Property $connection ([string]$request.module)
            if (!$module) { throw 'Общий модуль недоступен во внешнем соединении.' }
            Start-Modification
            try { $result = Method $module ([string]$request.method) }
            catch {
                if (Missing-DispatchMember $_) { $script:failure = 'unavailable' }
                throw
            }
            if ($result -is [bool] -and !$result) {
                $script:failure = 'error'
                throw 'Прикладная процедура COM вернула Ложь.'
            }
            return $true
        }
    }

    $manager = Property $connection 'ConfigurationExtensions'
    $extensions = @(Extension-List $manager)
    if ($request.operation -eq 'extensions') {
        return ,@($extensions | ForEach-Object {
            @{ name = [string](Property $_ 'Name'); version = [string](Property $_ 'Version'); active = [bool](Property $_ 'Active') }
        })
    }
    if ($request.operation -eq 'set_extensions_active') { return (Set-ExtensionsActive $manager $extensions) }
    $matching = @($extensions | Where-Object { (Property $_ 'Name') -eq $request.name })
    if ($matching.Count -gt 1) { throw 'В COM найдено несколько одноимённых расширений.' }
    if ($request.operation -eq 'delete_extension') {
        if ($matching.Count -eq 0) { return $false }
        Start-Modification
        [void](Method $matching[0] 'Delete')
        if (@(Extension-List $manager | Where-Object { (Property $_ 'Name') -eq $request.name }).Count) {
            throw 'Платформа не подтвердила удаление расширения.'
        }
        return $true
    }
    if ($request.operation -ne 'write_extension') { throw 'Неизвестная операция COM.' }
    $data = Method $connection 'NewObject' @('BinaryData', [string]$request.source)
    # Create(Data) reads the package without installing it. Builds without it use Designer.
    $candidate = Method $manager 'Create' @($data)
    if ((Property $candidate 'Name') -ne $request.name) {
        throw 'Имя расширения в CFE отличается от имени назначения.'
    }
    if ($matching.Count) { $extension = $matching[0] }
    else {
        $extension = $candidate
        $scope = Property (Property $connection 'ConfigurationExtensionScope') 'Infobase'
        Set-Property $extension 'Scope' $scope
    }
    $issues = Method $extension 'CheckCanApply' @($data)
    if ((Method $issues 'Count') -ne 0) { throw 'Проверка применимости через COM вернула замечания. Нужен вывод Конфигуратора.' }
    Start-Modification
    try {
        if ($matching.Count) { [void](Method $extension 'Write' @($data)) }
        else { [void](Method $extension 'Write') }
    } catch {
        if ((Exception-Message $_) -match '^(Предупреждение безопасности|Security warning)[\r\n]') {
            # The platform requested confirmation before opening the package.
            $script:failure = 'unavailable'
        }
        throw
    }
    $installed = @(Extension-List $manager | Where-Object { (Property $_ 'Name') -eq $request.name })
    if ($installed.Count -ne 1 -or (Property $installed[0] 'Version') -ne (Property $candidate 'Version')) {
        throw 'Платформа не подтвердила запись CFE под указанным именем и версией.'
    }
    return $true
}

function Cluster-State($info) {
    @{
        ConnectDenied = [bool](Property $info 'ConnectDenied')
        SessionsDenied = [bool](Property $info 'SessionsDenied')
        ScheduledJobsDenied = [bool](Property $info 'ScheduledJobsDenied')
        DeniedMessage = [string](Property $info 'DeniedMessage')
        DeniedFrom = ([datetime](Property $info 'DeniedFrom')).ToString('o')
        DeniedTo = ([datetime](Property $info 'DeniedTo')).ToString('o')
        PermissionCode = [string](Property $info 'PermissionCode')
    }
}

function Run-Cluster($connector) {
    $script:clusterStage = 'Подключение к агенту (ConnectAgent)'
    $script:failure = 'connect'
    $agent = Method $connector 'ConnectAgent' @([string]$request.endpoint)
    $script:failure = 'unavailable'
    $script:clusterStage = 'Чтение списка кластеров (GetClusters)'
    $clusters = @((Method $agent 'GetClusters') | Where-Object { [int](Property $_ 'MainPort') -eq $request.cluster_port })
    if ($clusters.Count -ne 1) { throw 'Агент COM должен найти ровно один кластер на указанном порту.' }
    $cluster = $clusters[0]
    $script:clusterStage = 'Аутентификация в кластере (Authenticate)'
    [void](Method $agent 'Authenticate' @($cluster, [string]$request.agent_user, [string]$request.agent_password))
    $script:clusterStage = 'Чтение списка информационных баз (GetInfoBases)'
    if ($request.operation -eq 'cluster_connection') {
        [void](Method $agent 'GetInfoBases' @($cluster))
        return $true
    }
    $short = @((Method $agent 'GetInfoBases' @($cluster)) | Where-Object { (Property $_ 'Name') -eq $request.database })
    if ($short.Count -ne 1) { throw 'Кластер COM должен найти ровно одну базу по её имени.' }
    $script:clusterStage = ''
    if ($request.operation -eq 'cluster_sessions' -or $request.operation -eq 'cluster_terminate') {
        $sessions = @((Method $agent 'GetInfoBaseSessions' @($cluster, $short[0])) | Where-Object { $_ -ne $null })
        if ($request.operation -eq 'cluster_sessions') {
            return ,@($sessions | ForEach-Object {
                @{ session = [int](Property $_ 'SessionID'); started = ([datetime](Property $_ 'StartedAt')).ToString('o') }
            })
        }
        $matches = @($sessions | Where-Object {
            [int](Property $_ 'SessionID') -eq $request.session -and
            ([datetime](Property $_ 'StartedAt')).ToString('o') -eq $request.started
        })
        if ($matches.Count -ne 1) { return $false }
        Start-Modification
        [void](Method $agent 'TerminateSession' @($cluster, $matches[0], [string]$request.message))
        return $true
    }

    $processes = @((Method $agent 'GetWorkingProcesses' @($cluster)) | Where-Object { Property $_ 'Running' })
    if (!$processes.Count) { throw 'Кластер COM не вернул запущенный рабочий процесс.' }
    $hostName = [string](Property $processes[0] 'HostName')
    if ($hostName.Contains(':') -and !$hostName.StartsWith('[')) { $hostName = '[' + $hostName + ']' }
    $processAddress = 'tcp://' + $hostName + ':' + (Property $processes[0] 'MainPort')
    $script:failure = 'connect'
    $working = Method $connector 'ConnectWorkingProcess' @($processAddress)
    $script:failure = 'unavailable'
    if ($request.user) { [void](Method $working 'AddAuthentication' @([string]$request.user, [string]$request.password)) }
    $matches = @((Method $working 'GetInfoBases') | Where-Object { (Property $_ 'Name') -eq $request.database })
    if ($matches.Count -ne 1) { throw 'Рабочий процесс COM должен найти ровно одну базу по её имени.' }
    $base = $matches[0]
    if ($request.operation -eq 'cluster_database') { return [string](Property $base 'DBName') }
    $state = Cluster-State $base
    $identity = ([string](Property $base 'DBServerName')) + '/' + ([string](Property $base 'DBName'))
    if ($request.operation -eq 'cluster_probe') { return @{ state = $state; identity = $identity } }
    if ($identity -ne $request.identity) { $script:failure = 'error'; throw 'Изменилось подключение базы к СУБД.' }
    $expected = $request.previous
    if ($request.operation -eq 'cluster_lock') {
        if ($state.ConnectDenied -ne $request.previous.ConnectDenied -or
                $state.SessionsDenied -ne $request.previous.SessionsDenied -or
                $state.ScheduledJobsDenied -ne $request.previous.ScheduledJobsDenied -or
                $state.DeniedMessage -ne $request.previous.DeniedMessage -or $state.PermissionCode -ne $request.previous.PermissionCode -or
                $state.DeniedFrom -ne $request.previous.DeniedFrom -or $state.DeniedTo -ne $request.previous.DeniedTo) {
            $script:failure = 'error'; throw 'Настройки блокировки базы изменились между проверкой и запуском.'
        }
        Set-Property $base 'DeniedFrom' ([datetime]::Now.AddMinutes(-1))
        Set-Property $base 'DeniedTo' ([datetime]::new(100, 1, 1))
        Set-Property $base 'DeniedMessage' ([string]$request.message)
        Set-Property $base 'PermissionCode' ([string]$request.permission_code)
        Set-Property $base 'ConnectDenied' $true
        Set-Property $base 'SessionsDenied' $true
        Set-Property $base 'ScheduledJobsDenied' $true
        $expected = @{
            ConnectDenied = $true
            SessionsDenied = $true
            ScheduledJobsDenied = $true
            DeniedMessage = $request.message
            PermissionCode = $request.permission_code
        }
    } elseif ($request.operation -eq 'cluster_restore') {
        if ($state.DeniedMessage -ne $request.message) {
            if ($state.ConnectDenied -or $state.SessionsDenied -or
                    $state.ScheduledJobsDenied -ne $request.previous.ScheduledJobsDenied) {
                $script:failure = 'error'; throw 'Блокировка изменена извне. Проверьте состояние базы.'
            }
            return $false
        }
        foreach ($name in @('ConnectDenied','SessionsDenied','ScheduledJobsDenied')) {
            Set-Property $base $name ([bool]$request.previous.$name)
        }
        foreach ($name in @('DeniedFrom','DeniedTo')) {
            Set-Property $base $name ([datetime]::Parse([string]$request.previous.$name, [Globalization.CultureInfo]::InvariantCulture))
        }
        Set-Property $base 'PermissionCode' ([string]$request.previous.PermissionCode)
        Set-Property $base 'DeniedMessage' ([string]$request.previous.DeniedMessage)
    } else { throw 'Неизвестная кластерная операция COM.' }
    Start-Modification
    [void](Method $working 'UpdateInfoBase' @($base))
    $updated = @((Method $working 'GetInfoBases') | Where-Object { (Property $_ 'Name') -eq $request.database })
    if ($updated.Count -ne 1) { throw 'Рабочий процесс не подтвердил изменение состояния базы.' }
    $confirmed = Cluster-State $updated[0]
    foreach ($name in @('ConnectDenied','SessionsDenied','ScheduledJobsDenied','DeniedMessage','PermissionCode')) {
        if ($confirmed[$name] -ne $expected.$name) { throw 'Рабочий процесс вернул неожиданное состояние блокировки базы.' }
    }
    return $true
}

try {
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using ComTypeKind = System.Runtime.InteropServices.ComTypes.TYPEKIND;

public static class DispatcherConnector {
    // This process owns exactly one call. Release children before their
    // connection, including COM objects returned in arrays by the cluster.
    private static readonly Stack<object> objects = new Stack<object>();
    private static readonly HashSet<object> seen = new HashSet<object>();
    private static IntPtr activationContext;
    private static UIntPtr activationCookie;

    // PowerShell's dynamic GetType() scans IDispatch and fails on overloaded Write methods.
    public static Type TypeOf(object value) { return value.GetType(); }

    public static void Track(object value) {
        if (value == null) return;
        if (Marshal.IsComObject(value)) {
            if (seen.Add(value)) objects.Push(value);
        } else if (value is object[]) {
            foreach (object item in (object[])value) Track(item);
        }
    }

    public static void Close() {
        try {
            seen.Clear();
            while (objects.Count != 0) {
                try { Marshal.FinalReleaseComObject(objects.Pop()); }
                catch (InvalidComObjectException) { } // Already disconnected.
            }
        } finally {
            if (activationContext != IntPtr.Zero) {
                DeactivateActCtx(0, activationCookie);
                ReleaseActCtx(activationContext);
                activationContext = IntPtr.Zero;
            }
        }
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct ActCtx {
        public int size;
        public uint flags;
        public string source;
        public ushort architecture;
        public ushort language;
        public string directory;
        public IntPtr resource;
        public string application;
        public IntPtr module;
    }

    [DllImport("kernel32.dll", EntryPoint = "CreateActCtxW", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateActCtx(ref ActCtx context);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool ActivateActCtx(IntPtr context, out UIntPtr cookie);
    [DllImport("kernel32.dll")]
    private static extern bool DeactivateActCtx(uint flags, UIntPtr cookie);
    [DllImport("kernel32.dll")]
    private static extern void ReleaseActCtx(IntPtr context);
    [DllImport("oleaut32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
    private static extern void LoadTypeLibEx(string path, int registration, out ITypeLib library);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr LoadLibraryEx(string path, IntPtr file, uint flags);
    [DllImport("kernel32.dll", CharSet = CharSet.Ansi, ExactSpelling = true, SetLastError = true)]
    private static extern IntPtr GetProcAddress(IntPtr library, string name);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetFactory(ref Guid clsid, ref Guid iid, out IntPtr factory);
    [ComImport, Guid("00000001-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IClassFactory {
        [PreserveSig] int CreateInstance(IntPtr outer, ref Guid iid, out IntPtr instance);
    }

    public static object Open(string path, string manifest) {
        ITypeLib library;
        LoadTypeLibEx(path, 2, out library); // REGKIND_NONE
        Track(library);
        Guid clsid = ConnectorClass(library);
        ActivateLibrary(manifest, library, clsid);
        IntPtr module = LoadLibraryEx(path, IntPtr.Zero, 8);
        if (module == IntPtr.Zero) throw new Win32Exception(Marshal.GetLastWin32Error());
        IntPtr entry = GetProcAddress(module, "DllGetClassObject");
        if (entry == IntPtr.Zero) throw new Win32Exception(Marshal.GetLastWin32Error());
        var getFactory = (GetFactory)Marshal.GetDelegateForFunctionPointer(entry, typeof(GetFactory));
        var factoryId = typeof(IClassFactory).GUID;
        IntPtr factory;
        Marshal.ThrowExceptionForHR(getFactory(ref clsid, ref factoryId, out factory));
        try {
            var handle = (IClassFactory)Marshal.GetTypedObjectForIUnknown(factory, typeof(IClassFactory));
            Track(handle);
            var dispatchId = new Guid("00020400-0000-0000-C000-000000000046");
            IntPtr dispatch;
            Marshal.ThrowExceptionForHR(handle.CreateInstance(IntPtr.Zero, ref dispatchId, out dispatch));
            try { return Marshal.GetObjectForIUnknown(dispatch); }
            finally { Marshal.Release(dispatch); }
        } finally { Marshal.Release(factory); }
    }

    private static void ActivateLibrary(string manifest, ITypeLib library, Guid clsid) {
        IntPtr attr;
        library.GetLibAttr(out attr);
        System.Runtime.InteropServices.ComTypes.TYPELIBATTR info;
        try {
            info = (System.Runtime.InteropServices.ComTypes.TYPELIBATTR)Marshal.PtrToStructure(
                attr, typeof(System.Runtime.InteropServices.ComTypes.TYPELIBATTR));
        } finally { library.ReleaseTLibAttr(attr); }

        string architecture = IntPtr.Size == 8 ? "amd64" : "x86";
        string xml = String.Format(CultureInfo.InvariantCulture,
            "<assembly xmlns='urn:schemas-microsoft-com:asm.v1' manifestVersion='1.0'>" +
            "<assemblyIdentity type='win32' name='Dispatcher1C.COMConnector' version='1.0.0.0' processorArchitecture='{0}'/>" +
            "<file name='comcntr.dll'><comClass clsid='{1:B}' tlbid='{2:B}'/>" +
            "<typelib tlbid='{2:B}' version='{3}.{4}' helpdir='.' resourceid='1'/></file></assembly>",
            architecture, clsid, info.guid, info.wMajorVerNum, info.wMinorVerNum);
        File.WriteAllText(manifest, xml);

        var context = new ActCtx { size = Marshal.SizeOf(typeof(ActCtx)), source = manifest };
        IntPtr handle = CreateActCtx(ref context);
        if (handle == new IntPtr(-1)) throw new Win32Exception(Marshal.GetLastWin32Error());
        if (!ActivateActCtx(handle, out activationCookie)) {
            int error = Marshal.GetLastWin32Error();
            ReleaseActCtx(handle);
            throw new Win32Exception(error);
        }
        activationContext = handle;
    }

    private static Guid ConnectorClass(ITypeLib library) {
        for (int i = 0; i < library.GetTypeInfoCount(); i++) {
            ComTypeKind kind;
            library.GetTypeInfoType(i, out kind);
            if (kind != ComTypeKind.TKIND_COCLASS) continue;
            string name, description, file;
            int context;
            library.GetDocumentation(i, out name, out description, out context, out file);
            if (name != "COMConnector") continue;
            ITypeInfo info;
            library.GetTypeInfo(i, out info);
            Track(info);
            IntPtr attr;
            info.GetTypeAttr(out attr);
            try { return ((System.Runtime.InteropServices.ComTypes.TYPEATTR)Marshal.PtrToStructure(attr, typeof(System.Runtime.InteropServices.ComTypes.TYPEATTR))).guid; }
            finally { info.ReleaseTypeAttr(attr); }
        }
        throw new InvalidOperationException("COMConnector class is absent from the platform type library.");
    }
}
'@
    $connector = [DispatcherConnector]::Open([string]$request.dll, [string]$request.manifest)
    [DispatcherConnector]::Track($connector)
    if ($request.operation.StartsWith('cluster_')) { $value = Run-Cluster $connector }
    else { $value = Run-Infobase $connector }
    $result = @{ status = 'ok'; value = $value }
} catch {
    $message = Exception-Message $_
    if ($script:clusterStage) { $message = "$($script:clusterStage). $message" }
    $result = @{ status = $script:failure; error = $message }
} finally {
    if ('DispatcherConnector' -as [type]) { [DispatcherConnector]::Close() }
}
[Console]::Out.WriteLine(($result | ConvertTo-Json -Compress -Depth 8))
