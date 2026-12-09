param([Parameter(Mandatory)][string]$DatabaseFile, [Parameter(Mandatory)][string]$OutputFile)
$ErrorActionPreference = 'Stop'
$file = Get-Item -LiteralPath $DatabaseFile
$volume = [IO.Path]::GetPathRoot($file.FullName)
if ($file.PSIsContainer -or $file.Name -ine '1Cv8.1CD' -or $volume -notmatch '^[A-Za-z]:\\$') {
    throw 'Expected a local 1Cv8.1CD file.'
}
# A junction or mounted directory can point to another physical volume.
$entry = $file
while ($null -ne $entry) {
    if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Select the original local database path without junctions or symbolic links.'
    }
    if ($entry -is [IO.FileInfo]) { $entry = $entry.Directory } else { $entry = $entry.Parent }
}
if (Test-Path -LiteralPath $OutputFile) { throw 'Output file already exists.' }

# Windows PowerShell's .NET Framework can reject GLOBALROOT paths before opening them.
Add-Type -TypeDefinition @"
using System.Runtime.InteropServices;
public static class DispatcherShadowFile {
    [DllImport("kernel32.dll", EntryPoint="CopyFileW", CharSet=CharSet.Unicode, SetLastError=true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool CopyFile(string source, string destination, bool failIfExists);
}
"@

# Hold a read-only sharing lock until the snapshot exists, refusing a live writer.
$lock = [IO.File]::Open($file.FullName, 'Open', 'Read', 'Read')
$id = $null
$snapshot = $null
try {
    $result = Invoke-CimMethod -ClassName Win32_ShadowCopy -MethodName Create -Arguments @{Volume=$volume; Context='ClientAccessible'}
    if ($result.ReturnValue -ne 0) { throw "VSS returned $($result.ReturnValue). Check privileges and volume support." }
    $id = [Guid]::Parse($result.ShadowID).ToString('B')
    $snapshot = Get-CimInstance -ClassName Win32_ShadowCopy -Filter "ID='$id'"
    if (!$snapshot -or $snapshot.ID -ine $id -or !$snapshot.DeviceObject) { throw "Snapshot unavailable: $id" }
    $lock.Dispose()
    $source = $snapshot.DeviceObject + '\' + $file.FullName.Substring($volume.Length)
    if (![DispatcherShadowFile]::CopyFile($source, [IO.Path]::GetFullPath($OutputFile), $true)) {
        throw [ComponentModel.Win32Exception]::new([Runtime.InteropServices.Marshal]::GetLastWin32Error())
    }
} finally {
    $lock.Dispose()
    if ($null -ne $id) {
        try {
            if (!$snapshot) { $snapshot = Get-CimInstance -ClassName Win32_ShadowCopy -Filter "ID='$id'" }
            if ($null -ne $snapshot -and $snapshot.ID -ieq $id) {
                Remove-CimInstance -InputObject $snapshot
            }
        } catch { throw "Unable to clean up snapshot $id. $($_.Exception.Message)" }
    }
}
