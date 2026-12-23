# Builds LinArtWissen.exe (PyInstaller) and the offline installer (Inno Setup 6.6 or newer).
#   powershell -ExecutionPolicy Bypass -File build\build.ps1 [-Python "C:\Program Files\Python312\python.exe"] [-Iscc path\ISCC.exe]
# Output: build\output\LinArtWissen-Setup-<version>.exe
param([string]$Python = "python", [string]$Iscc = "")
$ErrorActionPreference = "Stop"
$Build = $PSScriptRoot
$Root = Split-Path -Parent $Build
Set-Location $Build
$Version = (Select-String -Path "$Root\server.py" -Pattern '^VERSION = "(.+)"').Matches[0].Groups[1].Value

# 1) clean build environment
if (-not (Test-Path "$Build\venv\Scripts\python.exe")) { & $Python -m venv "$Build\venv" }
$Py = "$Build\venv\Scripts\python.exe"
& $Py -m pip install --disable-pip-version-check -q -r "$Root\requirements-app.txt" pyinstaller
if ($LASTEXITCODE) { throw "pip failed" }

# 2) search model (bge-m3, int8 ONNX, ~570 MB)
$M = "$Root\models\bge-m3-onnx"
New-Item -ItemType Directory -Force $M | Out-Null
foreach ($f in @(@("onnx/model_quantized.onnx", "model.onnx"), @("tokenizer.json", "tokenizer.json"))) {
    if (-not (Test-Path "$M\$($f[1])")) {
        curl.exe -L --fail --retry 5 -o "$M\$($f[1])" "https://huggingface.co/Xenova/bge-m3/resolve/main/$($f[0])"
        if ($LASTEXITCODE) { throw "model download failed" }
    }
}

# 3) version resource shown by Windows
$v = ($Version -split '\.') + @('0', '0', '0') | Select-Object -First 4
$t = $v -join ', '
@"
VSVersionInfo(ffi=FixedFileInfo(filevers=($t), prodvers=($t)), kids=[
 StringFileInfo([StringTable('040904B0', [StringStruct('CompanyName', 'LinArt Labs'), StringStruct('FileDescription', 'LinArt Wissen'),
  StringStruct('FileVersion', '$Version'), StringStruct('ProductName', 'LinArt Wissen'), StringStruct('ProductVersion', '$Version'),
  StringStruct('LegalCopyright', '(c) 2026 LinArt Labs')])]),
 VarFileInfo([VarStruct('Translation', [1033, 1200])])])
"@ | Set-Content "$Build\version.txt" -Encoding ASCII

# 4) exe
& $Py -m PyInstaller --noconfirm --clean --windowed --name LinArtWissen --icon "$Build\assets\icon.ico" --version-file "$Build\version.txt" `
    --paths $Root --hidden-import server --add-data "$Root\static;static" `
    --collect-all webview --collect-all pypdfium2 --collect-all pypdfium2_raw --collect-data docx --collect-submodules uvicorn `
    --exclude-module torch --exclude-module sentence_transformers --exclude-module transformers --exclude-module matplotlib --exclude-module tkinter `
    --distpath "$Build\dist" --workpath "$Build\work" --specpath "$Build\work" "$Root\app.py"
if ($LASTEXITCODE) { throw "PyInstaller failed" }

# Some wheel brings an old msvcp140.dll (14.16); onnxruntime crashes with it. Use the current VC++ runtime of this PC.
foreach ($n in 'msvcp140.dll', 'msvcp140_1.dll', 'msvcp140_2.dll', 'vcruntime140.dll', 'vcruntime140_1.dll', 'concrt140.dll') {
    if (Test-Path "$env:WINDIR\System32\$n") { Copy-Item "$env:WINDIR\System32\$n" "$Build\dist\LinArtWissen\_internal\$n" -Force }
}

# 5) installer
if (-not $Iscc) {
    $Iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup 7\ISCC.exe",
              "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $Iscc) { throw "Inno Setup not found (winget install JRSoftware.InnoSetup)" }
& $Iscc /Q "/DAppVersion=$Version" "$Build\installer.iss"
if ($LASTEXITCODE) { throw "Inno Setup failed" }
Get-ChildItem "$Build\output" | ForEach-Object { "{0:N0} MB  {1}" -f ($_.Length / 1MB), $_.FullName }
"BUILD OK $Version"
