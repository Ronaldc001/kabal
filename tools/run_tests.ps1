<#
.SYNOPSIS
    Full Kabal test run in small pieces: never one giant pytest run (GEMINI.md, "Commands").

.DESCRIPTION
    The non-visual suite is split alphabetically into -Chunks chunks (default 8, about 20 files each; 6 until 2026-11-17, when
    chunk 1 was stopped twice for low system memory). -Part N runs only chunk N of that split. Each chunk runs in its OWN
    pytest process, one after another, so the memory a long run accumulates (DESIGN_BACKLOG.md section 15) is given back between
    chunks. With -Visual the visual files (tests/test_visual_*.py) run one file per process instead.

    Every chunk has a deadline (-TimeoutMin, default 20 minutes, GEMINI.md rule 24); a chunk that passes it is stopped with its
    whole process tree and reported as TIMEOUT. One log per chunk goes to test-artifacts/logs/<yyyy-MM-dd>/ (git-ignored), with the
    free memory before the chunk at the top. At the end a table is printed: chunk | passed | failed | skipped | time.

    Exit code: 0 when every chunk ran to its end with no failure or error, else 1.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File tools\run_tests.ps1
    powershell -ExecutionPolicy Bypass -File tools\run_tests.ps1 -Visual
    powershell -ExecutionPolicy Bypass -File tools\run_tests.ps1 -Part 3
    powershell -ExecutionPolicy Bypass -File tools\run_tests.ps1 -Visual -Only test_visual_xps.py,test_visual_smoke_busy_overlay.py
#>
param(
    [switch]$Visual,
    [int]$Chunks = 8,
    [int]$Part = 0,
    [int]$TimeoutMin = 20,
    [string[]]$Only = @()
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

function Get-FreeMB {
    [int]((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1024)
}

function Get-Count([string]$text, [string]$word) {
    $m = [regex]::Match($text, "(\d+) $word")
    if ($m.Success) { return [int]$m.Groups[1].Value }
    return 0
}

# ------------------------------------------------------------------ which files, in which chunks
$all = Get-ChildItem -Path "tests" -Filter "test_*.py" | Where-Object { $_.Name -notlike "test_scratch_*" } | Sort-Object Name
if ($Visual) {
    $files = @($all | Where-Object { $_.Name -like "test_visual_*" })
} else {
    $files = @($all | Where-Object { $_.Name -notlike "test_visual_*" })
}
if ($Only.Count -gt 0) {
    $files = @($files | Where-Object { $Only -contains $_.Name })
}
if ($files.Count -eq 0) {
    Write-Host "No test files selected."
    exit 1
}

$groups = @()
if ($Visual) {
    foreach ($f in $files) { $groups += , @($f) }  # one visual file per process
} else {
    $n = [Math]::Max(1, [Math]::Min($Chunks, $files.Count))
    $size = [Math]::Ceiling($files.Count / $n)
    for ($i = 0; $i -lt $files.Count; $i += $size) {
        $end = [Math]::Min($i + $size, $files.Count) - 1
        $groups += , @($files[$i..$end])
    }
}
$firstIndex = 0
if ($Part -gt 0) {
    if ($Visual -or $Part -gt $groups.Count) {
        Write-Host ("-Part {0}: there are {1} chunk(s); -Part is for the non-visual chunks only." -f $Part, $groups.Count)
        exit 1
    }
    $firstIndex = $Part - 1
    $groups = , $groups[$firstIndex]
}

$stamp = Get-Date -Format "yyyy-MM-dd"
$logDir = Join-Path $repo "test-artifacts\logs\$stamp"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$kind = "chunk"
if ($Visual) { $kind = "visual" }
$runId = Get-Date -Format "HHmmss"
Write-Host ("{0} {1}(s), {2} file(s); logs in {3}" -f $groups.Count, $kind, $files.Count, $logDir)

# ------------------------------------------------------------------ run them one after another
$rows = @()
$bad = $false
for ($k = 0; $k -lt $groups.Count; $k++) {
    $group = $groups[$k]
    $label = "{0}{1:D2}" -f $kind, ($k + 1 + $firstIndex)
    if ($Visual) { $label = "visual_" + [IO.Path]::GetFileNameWithoutExtension($group[0].Name) }
    $log = Join-Path $logDir ("{0}_{1}.log" -f $runId, $label)
    $outFile = "$log.stdout"
    $errFile = "$log.stderr"
    $free = Get-FreeMB
    $names = @($group | ForEach-Object { "tests/" + $_.Name })
    $pyArgs = @("run", "pytest", "-p", "no:cacheprovider", "-q", "-rs")
    if ($Visual) { $pyArgs += @("-m", "visual") }
    $pyArgs += $names
    Write-Host ("[{0}] {1}: {2} file(s), free memory {3} MB" -f (Get-Date -Format "HH:mm:ss"), $label, $names.Count, $free)

    $watch = [Diagnostics.Stopwatch]::StartNew()
    $proc = Start-Process -FilePath "uv" -ArgumentList $pyArgs -NoNewWindow -PassThru `
        -RedirectStandardOutput $outFile -RedirectStandardError $errFile
    $finished = $proc.WaitForExit($TimeoutMin * 60 * 1000)
    $status = "done"
    if (-not $finished) {
        $status = "TIMEOUT"
        & taskkill /T /F /PID $proc.Id 2>$null | Out-Null
        $proc.WaitForExit(10000) | Out-Null
    }
    $watch.Stop()

    $header = @(
        "# $label  started $(Get-Date -Format s)  free memory before: $free MB",
        "# files: $($names -join ' ')",
        "# status: $status  elapsed: $([int]$watch.Elapsed.TotalSeconds) s",
        ""
    )
    $body = @()
    if (Test-Path $outFile) { $body += Get-Content $outFile }
    if (Test-Path $errFile) { $body += Get-Content $errFile }
    ($header + $body) | Out-File -FilePath $log -Encoding utf8
    Remove-Item $outFile, $errFile -ErrorAction SilentlyContinue

    $text = ($body | Select-Object -Last 40) -join "`n"
    $passed = Get-Count $text "passed"
    $failed = (Get-Count $text "failed") + (Get-Count $text "error")
    $skipped = Get-Count $text "skipped"
    $summary = [regex]::IsMatch($text, "\d+ (passed|failed|error|skipped|deselected)")
    if ($status -eq "done" -and -not $summary) { $status = "NO SUMMARY" }
    if ($status -ne "done" -or $failed -gt 0) { $bad = $true }
    $rows += [pscustomobject]@{
        chunk   = $label
        passed  = $passed
        failed  = $failed
        skipped = $skipped
        time    = "{0:mm\:ss}" -f $watch.Elapsed
        freeMB  = $free
        status  = $status
    }
}

Write-Host ""
$rows | Format-Table -AutoSize chunk, passed, failed, skipped, time, freeMB, status | Out-String | Write-Host
$total = ($rows | Measure-Object passed -Sum).Sum
$totalFailed = ($rows | Measure-Object failed -Sum).Sum
Write-Host ("Total: {0} passed, {1} failed or errors, logs in {2}" -f $total, $totalFailed, $logDir)
if ($bad) { exit 1 }
exit 0
