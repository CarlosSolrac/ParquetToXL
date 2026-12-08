# Measure a dedicated Excel instance opening one local workbook.
# Usage: .\gates\gate_excel_open_memory.ps1 -Workbook <path> -MaxExcelGiB 20 -MinFreeGiB 4
# This is a manual experiment, not a CI test or a 16-GiB machine simulation.
param(
    [Parameter(Mandatory)][string]$Workbook,
    [Parameter(Mandatory)][double]$MaxExcelGiB,
    [Parameter(Mandatory)][double]$MinFreeGiB,
    [int]$TimeoutSeconds = 1800,
    [switch]$Worker,
    [string]$StateDirectory,
    [string]$ExistingExcelIds
)

$ErrorActionPreference = 'Stop'

if ($Worker) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class ExcelWindowProcess {
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr handle, out uint pid);
}
'@
    $excel = $null
    $book = $null
    $owned = $false
    try {
        $excel = New-Object -ComObject Excel.Application
        [uint32]$excelPid = 0
        [void][ExcelWindowProcess]::GetWindowThreadProcessId([IntPtr]$excel.Hwnd, [ref]$excelPid)
        if ($excelPid -eq 0 -or @($ExistingExcelIds -split ',') -contains [string]$excelPid) {
            throw 'Excel did not create an identifiable new instance; no existing instance will be closed.'
        }
        $owned = $true
        $excel.Visible = $false
        $excel.DisplayAlerts = $false
        [IO.File]::WriteAllText((Join-Path $StateDirectory 'pid.txt'), [string]$excelPid)
        $book = $excel.Workbooks.Open($Workbook, 0, $true)
        [IO.File]::WriteAllText((Join-Path $StateDirectory 'opened.txt'), "sheets=$($book.Worksheets.Count)")
        while (-not (Test-Path (Join-Path $StateDirectory 'stop.txt'))) {
            Start-Sleep -Milliseconds 250
        }
    } catch {
        [IO.File]::WriteAllText((Join-Path $StateDirectory 'error.txt'), $_.Exception.ToString())
        exit 1
    } finally {
        if ($owned -and $null -ne $book) { $book.Close($false) }
        if ($owned -and $null -ne $excel) { $excel.Quit() }
    }
    exit 0
}

if ($MaxExcelGiB -le 0 -or $MinFreeGiB -le 0 -or $TimeoutSeconds -le 0) {
    throw 'Memory limits and timeout must be positive.'
}
$workbookPath = (Resolve-Path -LiteralPath $Workbook).Path
$state = Join-Path ([IO.Path]::GetTempPath()) ("pqx-excel-memory-" + [guid]::NewGuid().ToString('N'))
[void](New-Item -ItemType Directory -Path $state)
$existing = (@('0') + @((Get-Process -Name EXCEL -ErrorAction SilentlyContinue).Id)) -join ','
$workerProcess = $null
$excelPid = 0
[long]$peakWorking = 0
[long]$peakPrivate = 0
$minimumFree = [double]::PositiveInfinity
$outcome = 'not-started'
$started = [Diagnostics.Stopwatch]::StartNew()
try {
    $free = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory * 1024
    if ($free -lt $MinFreeGiB * 1GB) { throw 'Available system memory is already below the safety floor.' }
    $arguments = @('-NoProfile', '-File', "`"$PSCommandPath`"", '-Workbook', "`"$workbookPath`"", '-MaxExcelGiB', $MaxExcelGiB, '-MinFreeGiB', $MinFreeGiB,
        '-Worker', '-StateDirectory', "`"$state`"", '-ExistingExcelIds', "`"$existing`"")
    $workerProcess = Start-Process -FilePath 'powershell.exe' -ArgumentList $arguments -PassThru -WindowStyle Hidden
    while ($true) {
        $free = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory * 1024
        $minimumFree = [Math]::Min($minimumFree, $free)
        $pidFile = Join-Path $state 'pid.txt'
        if ($excelPid -eq 0 -and (Test-Path $pidFile)) {
            $excelPid = [int](Get-Content $pidFile -Raw)
        }
        if ($excelPid -gt 0) {
            $excelProcess = Get-Process -Id $excelPid -ErrorAction SilentlyContinue
            if ($excelProcess) {
                $peakWorking = [Math]::Max([long]$peakWorking, [long]$excelProcess.PeakWorkingSet64)
                $peakPrivate = [Math]::Max([long]$peakPrivate, [long]$excelProcess.PrivateMemorySize64)
            }
        }
        if ($free -lt $MinFreeGiB * 1GB) { $outcome = 'stopped-free-memory-floor'; break }
        if ($peakPrivate -gt $MaxExcelGiB * 1GB -or $peakWorking -gt $MaxExcelGiB * 1GB) { $outcome = 'stopped-excel-memory-limit'; break }
        if (Test-Path (Join-Path $state 'opened.txt')) { $outcome = 'opened'; break }
        if ($started.Elapsed.TotalSeconds -gt $TimeoutSeconds) { $outcome = 'timeout'; break }
        $workerProcess.Refresh()
        if ($workerProcess.HasExited) { $outcome = 'worker-failed'; break }
        Start-Sleep -Milliseconds 250
    }
    $errorText = if (Test-Path (Join-Path $state 'error.txt')) { Get-Content (Join-Path $state 'error.txt') -Raw } else { $null }
    [ordered]@{
        workbook = $workbookPath
        outcome = $outcome
        elapsed_seconds = [Math]::Round($started.Elapsed.TotalSeconds, 2)
        excel_pid = $excelPid
        peak_working_set_bytes = $peakWorking
        sampled_peak_private_bytes = $peakPrivate
        minimum_available_bytes = [long]$minimumFree
        detail = $errorText
    } | ConvertTo-Json
} finally {
    if ($workerProcess -and -not $workerProcess.HasExited) {
        if ($outcome -eq 'opened') {
            [IO.File]::WriteAllText((Join-Path $state 'stop.txt'), 'stop')
            [void]$workerProcess.WaitForExit(15000)
        }
        if (-not $workerProcess.HasExited) {
            if ($excelPid -gt 0 -and (Get-Process -Id $excelPid -ErrorAction SilentlyContinue)) {
                Stop-Process -Id $excelPid
            }
            Stop-Process -Id $workerProcess.Id -ErrorAction SilentlyContinue
        }
    }
    Remove-Item -LiteralPath $state -Recurse -Force
}
