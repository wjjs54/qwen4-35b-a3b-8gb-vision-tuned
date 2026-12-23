param([switch]$RuntimeOnly)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
function Confirm-Artifact($File,$Hash) {
    if ((Get-FileHash -LiteralPath $File -Algorithm SHA256).Hash -ne $Hash) {
        throw "SHA256 mismatch: $File"
    }
}
function Get-Artifact($Url,$File,$Hash) {
    if (!(Test-Path -LiteralPath $File)) {
        curl.exe -fL --retry 4 -o "$File.tmp" $Url
        if ($LASTEXITCODE) { throw "Download failed: $Url" }
        Confirm-Artifact "$File.tmp" $Hash
        Move-Item -LiteralPath "$File.tmp" -Destination $File
    }
    Confirm-Artifact $File $Hash
}
New-Item -ItemType Directory -Force .cache,Logs,cuda,Models/Basalt/ple8 | Out-Null
$gpu = @(nvidia-smi --query-gpu=name,compute_cap --format=csv,noheader)
if ($LASTEXITCODE -or $gpu.Count -ne 1 -or $gpu[0] -notmatch '12\.0$') { throw 'Expected one Blackwell sm_120 GPU. Check nvidia-smi.' }
Write-Host $gpu[0]
Confirm-Artifact 'vision-tuned-win64.zip' '10c64c661519221a281d16e00ff06198a453fde09927f8067b3d0e000472b373'
Confirm-Artifact 'Data/expert_profiles/NVX_Window.prof' 'af6c71de9596e393081539b051a8549f4318b4ba244c5c9eecf9818e3b88aa27'
if (!(Test-Path engine/bin/basalt.exe)) { Expand-Archive vision-tuned-win64.zip .cache/native -Force; New-Item -ItemType Directory -Force engine/bin | Out-Null; Copy-Item .cache/native/bin/basalt.exe engine/bin }
Confirm-Artifact engine/bin/basalt.exe 'D7A97394929E9C851E92656E06DE55B59F8616B7A46AC2C75DE08A2B1408CD8B'
Confirm-Artifact engine/basalt-vision.exe '7A9197E1F3C57CCD9458313C19D5A5177CD10B4A8A132372123097B2C14A9AED'
Copy-Item engine/basalt-vision.exe engine/bin/basalt-vision.exe -Force
Get-Artifact 'https://github.com/astral-sh/uv/releases/download/0.13.13/uv-x86_64-pc-windows-msvc.zip' '.cache/uv.zip' 'b656d0fee47bfac6d2656743c74131b248aaadcfa7359fa0b0c05b07d8ed576a'
Expand-Archive .cache/uv.zip .cache/uv -Force
& .cache/uv/uv.exe sync --project engine --frozen --no-dev --python 3.12
if ($LASTEXITCODE) { throw 'Python environment failed' }
$cuda = (Get-Content Configs/runtime_manifest.json -Raw | ConvertFrom-Json).'llama.cpp'
$dll = $cuda.files[1]
Get-Artifact "$($cuda.base)/$($dll.name)" ".cache/$($dll.name)" $dll.sha256
Expand-Archive ".cache/$($dll.name)" cuda -Force
$env:PATH = "$PSScriptRoot\cuda;" + $env:PATH
& engine/.venv/Scripts/python.exe -u Scripts/setup_model.py @args --runtime-only=$RuntimeOnly
if ($LASTEXITCODE) { throw 'Setup failed. See output above.' }

