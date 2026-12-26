# Installs Jarvis into this folder. Nothing is installed system-wide, and no security setting is changed.
param([switch]$NoShortcut)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-Location $PSScriptRoot

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host 'Jarvis needs uv, a small tool that sets up Python. Install it with this command, open a new window, and run install.ps1 again:'
    Write-Host '    winget install --id astral-sh.uv'
    exit 1
}

Write-Host '1 of 4  Python and packages'
if (-not (Test-Path '.venv\Scripts\python.exe')) { uv venv --python 3.13 .venv; if ($LASTEXITCODE) { exit 1 } }
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
if ($LASTEXITCODE) { exit 1 }

Write-Host '2 of 4  Voice files (about 380 MB)'
$files = @(
    @('voice-model\kokoro-v1.0.onnx', 'https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx', '7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5'),
    @('voice-model\voices-v1.0.bin', 'https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin', 'bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d'),
    @('voiceprint-model\model.onnx', 'https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/f0c48c298fd835726c27956a5d617bad7115627e/voxceleb_resnet34_LM.onnx', '7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068')
)
foreach ($file in $files) {
    $path, $address, $hash = $file
    if ((Test-Path $path) -and (Get-FileHash $path -Algorithm SHA256).Hash -eq $hash) { continue }
    New-Item -ItemType Directory -Force (Split-Path $path) | Out-Null
    curl.exe -L --fail --retry 3 -o "$path.part" $address
    if ($LASTEXITCODE) { Write-Host "Could not download $address"; exit 1 }
    if ((Get-FileHash "$path.part" -Algorithm SHA256).Hash -ne $hash) {
        Remove-Item "$path.part"
        Write-Host "$path is not the expected file, so it was deleted. Please try again."
        exit 1
    }
    Move-Item -Force "$path.part" $path
}

Write-Host '3 of 4  Speech recognition (about 670 MB)'
.\.venv\Scripts\python.exe -m freefall speech-model install parakeet:v3
if ($LASTEXITCODE) { exit 1 }

Write-Host '4 of 4  Desktop icon'
if (-not $NoShortcut) {
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'Jarvis.lnk'))
    $link.TargetPath = "$PSScriptRoot\.venv\Scripts\pythonw.exe"
    $link.Arguments = "`"$PSScriptRoot\jarvis.pyw`""
    $link.WorkingDirectory = $PSScriptRoot
    $link.IconLocation = "$PSScriptRoot\jarvis.ico"
    $link.Description = 'Jarvis voice assistant'
    $link.Save()
}
Write-Host 'Done. Open Jarvis from the desktop, choose an AI model in Settings, then train your voice.'
