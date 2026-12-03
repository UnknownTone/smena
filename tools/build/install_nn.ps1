# SMENA - neural networks for photo preparation on Windows (SAM 2 + LaMa).
# The Windows build of SMENA has no neural networks inside. This script sets up a separate Python with them.
#
# Run (PowerShell):
#   powershell -ExecutionPolicy Bypass -File install_nn.ps1               # into C:\SMENA-nn
#   powershell -ExecutionPolicy Bypass -File install_nn.ps1 -Dir D:\nn    # into another folder
#   powershell -ExecutionPolicy Bypass -File install_nn.ps1 -Cpu          # no NVIDIA card: PyTorch for the CPU
#
# Needs: Python 3.12 (python.org, "py" launcher), internet, ~6 GB of disk (~3 GB to download with CUDA).
# Safe to run again: whatever is already installed or downloaded is skipped.
# Afterwards: SMENA -> PHOTOS -> PYTHON -> <Dir>\.venv-prep\Scripts\python.exe
param(
    [string]$Dir = "C:\SMENA-nn",
    [switch]$Cpu
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$SAM2 = "https://github.com/facebookresearch/sam2/archive/2b90b9f5ceec907a1c18123530e92e794ad901a4.zip"
$FETCH_URL = "https://raw.githubusercontent.com/UnknownTone/smena/build-0.9.5/tools/build/fetch_models.py"

function Step($text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Yellow }
function Run($exe, [string[]]$arguments) {
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "failed: $exe $($arguments -join ' ')" }
}

# Python 3.12
Step "Python 3.12"
$py = $null
try { $py = (& py -3.12 -c "import sys; print(sys.executable)" 2>$null) } catch { }
if (-not $py) {
    Write-Host "Python 3.12 not found. Install it from https://www.python.org/downloads/windows/ and run this script again." -ForegroundColor Red
    exit 1
}
Write-Host $py

# disk space
New-Item -ItemType Directory -Force $Dir | Out-Null
$free = (Get-PSDrive -Name (Split-Path -Qualifier (Resolve-Path $Dir)).TrimEnd(':')).Free / 1GB
if ($free -lt 6) { Write-Host ("Only {0:N1} GB free on the disk, about 6 GB is needed." -f $free) -ForegroundColor Red; exit 1 }

# virtual environment
$venv = Join-Path $Dir ".venv-prep"
$python = Join-Path $venv "Scripts\python.exe"
Step "Environment $venv"
if (-not (Test-Path $python)) { Run $py @("-m", "venv", $venv) }
Run $python @("-m", "pip", "install", "-q", "--upgrade", "pip", "setuptools", "wheel")

# PyTorch: CUDA if there is an NVIDIA card, otherwise CPU
$cuda = (-not $Cpu) -and [bool](Get-Command nvidia-smi -ErrorAction SilentlyContinue)
$index = if ($cuda) { "https://download.pytorch.org/whl/cu126" } else { "https://download.pytorch.org/whl/cpu" }
Step ("PyTorch (" + $(if ($cuda) { "CUDA, ~2.5 GB" } else { "CPU, ~200 MB" }) + ")")
Run $python @("-m", "pip", "install", "torch==2.14.1", "torchvision==0.29.1", "--index-url", $index)

# the rest: same versions as the macOS build (requirements-nn.txt)
Step "SAM 2, LaMa, OpenCV"
Run $python @("-m", "pip", "install", "numpy==1.26.4", "Pillow==10.4.0", "hydra-core==1.3.7", "omegaconf==2.3.1",
              "iopath==0.1.10", "tqdm==4.70.1", "fire", "opencv-python==4.11.0.86")
Run $python @("-m", "pip", "install", "--no-deps", "simple-lama-inpainting==0.1.2")
$env:SAM2_BUILD_CUDA = "0"                    # pure Python, no compiler needed
Run $python @("-m", "pip", "install", "--no-deps", "--no-build-isolation", $SAM2)

# models (~500 MB, checked by sha256): <Dir>\models - SMENA looks for them next to .venv-prep
Step "Models (SAM 2.1 base+, big-lama)"
$fetchPy = Join-Path $Dir "fetch_models.py"
Invoke-WebRequest -UseBasicParsing -Uri $FETCH_URL -OutFile $fetchPy
Run $python @($fetchPy, (Join-Path $Dir "models"))

# check
Step "Check"
Run $python @("-c", "import torch, sam2, simple_lama_inpainting, cv2; print('torch', torch.__version__, '- runs on', 'GPU (CUDA)' if torch.cuda.is_available() else 'CPU')")

Write-Host ""
Write-Host "Done. In SMENA: PHOTOS -> PYTHON -> Choose... ->" -ForegroundColor Green
Write-Host "  $python" -ForegroundColor Green
