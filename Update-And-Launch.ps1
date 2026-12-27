# Install for the current Windows user and check for updates at launch.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$repo = 'ambarroots89/Avenryq_WaterMark_Remover'
$root = Join-Path $env:LOCALAPPDATA 'WatermarkRemover'
$releases = Join-Path $root 'versions'
$launcher = 'Start-Watermark-Remover.bat'
$shortcutPath = Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) 'Watermark Remover.lnk'
$legacyApp = Join-Path $root 'app'
$exe = $null
$installedVersion = [version]'0.0'

New-Item -ItemType Directory -Force -Path $root, $releases | Out-Null
try {
    $lock = [System.IO.File]::Open((Join-Path $root 'update.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
} catch [System.IO.IOException] {
    Write-Host 'Watermark Remover is already starting in another window.'
    exit 0
}

try {
    Get-ChildItem -LiteralPath $releases -File -Filter 'WatermarkRemover-*.exe' | ForEach-Object {
        if ($_.BaseName -match '^WatermarkRemover-(\d+\.\d+\.\d+(\.\d+)?)$') {
            $candidate = [version]$Matches[1]
            if ($candidate -gt $installedVersion) {
                $exe = $_.FullName
                $installedVersion = $candidate
            }
        }
    }
    if (-not $exe -and (Test-Path -LiteralPath (Join-Path $legacyApp 'WatermarkRemover.exe'))) {
        $exe = Join-Path $legacyApp 'WatermarkRemover.exe'
        $legacyVersion = Join-Path $legacyApp 'VERSION'
        if (Test-Path -LiteralPath $legacyVersion) {
            $candidate = $null
            if ([version]::TryParse((Get-Content -Raw -LiteralPath $legacyVersion).Trim(), [ref]$candidate)) {
                $installedVersion = $candidate
            }
        }
    }

    try {
        $headers = @{ 'User-Agent' = 'WatermarkRemover'; 'Accept' = 'application/vnd.github+json' }
        $release = Invoke-RestMethod -UseBasicParsing -TimeoutSec 8 -Uri "https://api.github.com/repos/$repo/releases/latest" -Headers $headers
        if ($release.tag_name -notmatch '^v(\d+\.\d+\.\d+(\.\d+)?)$') { throw 'The release version is invalid.' }
        $version = [version]$Matches[1]
        if (-not $exe -or $version -gt $installedVersion) {
            $assetName = 'WatermarkRemover-Windows.zip'
            $asset = $release.assets | Where-Object name -EQ $assetName | Select-Object -First 1
            if (-not $asset -or $asset.digest -notmatch '^sha256:([0-9a-f]{64})$') {
                throw 'The published download or its checksum is missing.'
            }
            $expectedHash = $Matches[1]
            $download = Join-Path $root 'download.zip.part'
            $pending = Join-Path $releases 'WatermarkRemover.exe.part'
            $target = Join-Path $releases "WatermarkRemover-$version.exe"
            try {
                Write-Host "Downloading Watermark Remover $version. Keep this window open."
                Invoke-WebRequest -UseBasicParsing -TimeoutSec 900 -Uri "https://github.com/$repo/releases/download/v$version/$assetName" -OutFile $download
                if ((Get-FileHash -LiteralPath $download -Algorithm SHA256).Hash -ne $expectedHash) {
                    throw 'The download did not match the published checksum.'
                }
                Add-Type -AssemblyName System.IO.Compression.FileSystem
                $archive = [System.IO.Compression.ZipFile]::OpenRead($download)
                try {
                    $entry = $archive.GetEntry('WatermarkRemover.exe')
                    if (-not $entry -or $entry.Length -eq 0) { throw 'The download is missing the app.' }
                    [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $pending, $true)
                } finally {
                    $archive.Dispose()
                }
                [System.IO.File]::Move($pending, $target)
                $exe = $target
            } finally {
                Remove-Item -LiteralPath $download, $pending -Force -ErrorAction SilentlyContinue
            }
        }
    } catch {
        if (-not $exe) {
            Write-Host $_.Exception.Message -ForegroundColor Red
            Write-Host 'Connect to the internet and run the installer again.'
            exit 1
        }
        Write-Host 'The update check could not finish. Opening your installed version.'
    }

    try {
        if ($PSScriptRoot -ine $root) {
            Copy-Item -LiteralPath $PSCommandPath, (Join-Path $PSScriptRoot $launcher) -Destination $root -Force
        }
        if (-not (Test-Path -LiteralPath $shortcutPath)) {
            $shell = New-Object -ComObject WScript.Shell
            $shortcut = $shell.CreateShortcut($shortcutPath)
            $shortcut.TargetPath = Join-Path $root $launcher
            $shortcut.WorkingDirectory = $root
            $shortcut.IconLocation = "$exe,0"
            $shortcut.Save()
        }
    } catch {
        Write-Host "Could not create the desktop shortcut. You can still open $launcher." -ForegroundColor Yellow
    }
    Start-Process -FilePath $exe
} finally {
    $lock.Dispose()
}
