# Makes dist\RaceEngineerSetup.exe, the file people download.
#   powershell -ExecutionPolicy Bypass -File build.ps1
# Needs Python 3.13 with the packages from start.bat plus pyinstaller, and Inno Setup 6.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$py = "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe"
$iscc = "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
$work = "$env:TEMP\race-engineer-build"      # a short path, because Inno Setup can't read paths over 260 characters

$version = & $py -c "import updates; print(updates.VERSION)"
if ($LASTEXITCODE -ne 0) { throw 'No version' }

& $py -m PyInstaller --noconfirm --log-level WARN --windowed --name 'Race Engineer' --icon "$PSScriptRoot\app.ico" `
    --distpath "$work\dist" --workpath "$work\work" --specpath $work `
    --add-data "$PSScriptRoot\ui.html;." --add-data "$PSScriptRoot\radar.html;." --add-data "$PSScriptRoot\config.json;." --add-data "$PSScriptRoot\LICENSE;." `
    --collect-data kokoro_onnx --collect-data faster_whisper --collect-data phonemizer --collect-all espeakng_loader `
    --copy-metadata kokoro-onnx --copy-metadata phonemizer main.py
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }

& $iscc /Qp "/DVersion=$version" "/DSource=$work\dist\Race Engineer" "/O$work" installer.iss
if ($LASTEXITCODE -ne 0) { throw 'Inno Setup failed' }
New-Item -ItemType Directory -Force dist | Out-Null
Copy-Item "$work\RaceEngineerSetup.exe" dist
Get-Item dist\RaceEngineerSetup.exe | ForEach-Object { "$($_.Name) $version, $([int]($_.Length / 1MB)) MB" }
