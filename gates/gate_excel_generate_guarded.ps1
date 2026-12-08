# Generate a fixture while monitoring system memory. Targets must not already exist.
param(
    [Parameter(Mandatory)][string]$Workbook,
    [Parameter(Mandatory)][int]$RowsPerSheet,
    [Parameter(Mandatory)][int]$Sheets,
    [Parameter(Mandatory)][double]$MinFreeGiB,
    [int]$TimeoutSeconds = 3600
)

$ErrorActionPreference = 'Stop'
if ($MinFreeGiB -le 0 -or $TimeoutSeconds -le 0) { throw 'Memory floor and timeout must be positive.' }
if (Test-Path -LiteralPath $Workbook) { throw "Refusing to overwrite $Workbook" }
$output = "$Workbook.generator.stdout"
$errors = "$Workbook.generator.stderr"
if ((Test-Path -LiteralPath $output) -or (Test-Path -LiteralPath $errors)) { throw 'Generator log path already exists.' }
$python = (Resolve-Path '.venv\Scripts\python.exe').Path
$writer = $null
$outcome = 'not-started'
$started = [Diagnostics.Stopwatch]::StartNew()
$minimumFree = [double]::PositiveInfinity
try {
    $free = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory * 1024
    if ($free -lt $MinFreeGiB * 1GB) { throw 'Available memory is already below the safety floor.' }
    $arguments = @('-m', 'gates.gate_excel_memory_fixture', "`"$Workbook`"", '--rows-per-sheet', $RowsPerSheet, '--sheets', $Sheets)
    $writer = Start-Process -FilePath $python -ArgumentList $arguments -PassThru -RedirectStandardOutput $output -RedirectStandardError $errors -WindowStyle Hidden
    while ($true) {
        $free = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory * 1024
        $minimumFree = [Math]::Min($minimumFree, $free)
        if ($free -lt $MinFreeGiB * 1GB) { $outcome = 'stopped-free-memory-floor'; break }
        if ($started.Elapsed.TotalSeconds -gt $TimeoutSeconds) { $outcome = 'timeout'; break }
        $writer.Refresh()
        if ($writer.HasExited) { $outcome = if ($writer.ExitCode -eq 0) { 'generated' } else { 'generator-failed' }; break }
        Start-Sleep -Milliseconds 250
    }
    [ordered]@{
        outcome = $outcome
        elapsed_seconds = [Math]::Round($started.Elapsed.TotalSeconds, 2)
        minimum_available_bytes = [long]$minimumFree
        output = Get-Content -LiteralPath $output -Raw
        error = Get-Content -LiteralPath $errors -Raw
    } | ConvertTo-Json
} finally {
    if ($writer -and -not $writer.HasExited) {
        $processes = @(Get-CimInstance Win32_Process)
        $descendants = [System.Collections.Generic.List[int]]::new()
        $descendants.Add($writer.Id)
        for ($index = 0; $index -lt $descendants.Count; $index++) {
            foreach ($child in $processes) {
                if ($child.ParentProcessId -eq $descendants[$index]) { $descendants.Add([int]$child.ProcessId) }
            }
        }
        for ($index = $descendants.Count - 1; $index -ge 0; $index--) {
            Stop-Process -Id $descendants[$index] -ErrorAction SilentlyContinue
        }
    }
}
