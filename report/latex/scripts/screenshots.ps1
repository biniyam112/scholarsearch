# Retake the two web interface screenshots used in the report, with headless Chrome (Windows).
# Start the app first:  python -m scholarsearch.web --preload-model
# Then:                 powershell -File report/latex/scripts/screenshots.ps1
param(
    [string]$OutDir = (Join-Path $PSScriptRoot "..\figures"),
    [string]$BaseUrl = "http://127.0.0.1:8600",
    [string]$Chrome = "C:\Program Files\Google\Chrome\Application\chrome.exe"
)

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$OutDir = (Resolve-Path $OutDir).Path
$profileDir = Join-Path ([IO.Path]::GetTempPath()) "scholarsearch-screenshots"   # a throwaway browser profile
$shots = @(
    @("ui-search.png", "$BaseUrl/?q=llm+hallucinations&mode=hybrid"),
    @("ui-trends.png", "$BaseUrl/?view=trends")
)
foreach ($shot in $shots) {
    $file = Join-Path $OutDir $shot[0]
    $arguments = @("--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1.5",
        "--user-data-dir=`"$profileDir`"", "--window-size=1360,860", "--virtual-time-budget=45000",
        "--screenshot=`"$file`"", "`"$($shot[1])`"")
    $process = Start-Process -FilePath $Chrome -ArgumentList $arguments -PassThru -WindowStyle Hidden
    if (-not $process.WaitForExit(90000)) { $process.Kill(); Write-Error "timed out: $($shot[0])"; continue }
    if (Test-Path $file) { "wrote $file" } else { Write-Error "no screenshot: $($shot[0])" }
}
