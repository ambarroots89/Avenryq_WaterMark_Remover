param([Parameter(Mandatory=$true)][string]$InstallSource)
$ErrorActionPreference = 'Stop'
$owner = 'ambarroots89'
$repo = 'Avenryq_WaterMark_Remover'
$root = Join-Path $env:LOCALAPPDATA 'WatermarkRemover'
$app = Join-Path $root 'app'
$exe = Join-Path $app 'WatermarkRemover.exe'
$versionFile = Join-Path $app 'VERSION'
$temp = Join-Path $root 'update.zip'
New-Item -ItemType Directory -Force -Path $root | Out-Null
try {
    $headers = @{ 'User-Agent' = 'WatermarkRemover'; 'Accept' = 'application/vnd.github+json' }
    $release = Invoke-RestMethod -Uri "https://api.github.com/repos/$owner/$repo/releases/latest" -Headers $headers
    $asset = $release.assets | Where-Object name -EQ 'WatermarkRemover-Windows.zip' | Select-Object -First 1
    if (-not $asset) { throw 'The Windows app package is not published yet.' }
    $remoteVersion = $release.tag_name -replace '^v', ''
    $localVersion = if (Test-Path -LiteralPath $versionFile) { (Get-Content -Raw -LiteralPath $versionFile).Trim() } else { '' }
    if ($localVersion -ne $remoteVersion -or -not (Test-Path -LiteralPath $exe)) {
        Write-Host "Installing Watermark Remover $remoteVersion..."
        Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $temp
        $stage = Join-Path $root 'staging'
        if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
        Expand-Archive -LiteralPath $temp -DestinationPath $stage -Force
        $payload = Join-Path $stage 'WatermarkRemover.exe'
        if (-not (Test-Path -LiteralPath $payload)) { throw 'Downloaded package is missing the app.' }
        New-Item -ItemType Directory -Force -Path $app | Out-Null
        Copy-Item -LiteralPath $payload -Destination $exe -Force
        Set-Content -LiteralPath $versionFile -Value $remoteVersion -Encoding ascii
        Remove-Item -LiteralPath $stage -Recurse -Force
        Remove-Item -LiteralPath $temp -Force
    }
} catch {
    if (-not (Test-Path -LiteralPath $exe)) {
        Write-Host $_.Exception.Message -ForegroundColor Red
        Write-Host 'Connect to the internet and run this launcher again after the first GitHub release is published.'
        exit 1
    }
    Write-Host 'Update check failed. Starting the installed version.'
}
Start-Process -FilePath $exe
