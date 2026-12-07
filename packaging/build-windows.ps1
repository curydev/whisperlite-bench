<#
Build the Windows x64 app: packaging/dist/whisperlite-win-x64.zip

  powershell -ExecutionPolicy Bypass -File packaging/build-windows.ps1

Needs: git, uv, Visual Studio 2022 (or Build Tools) with the C++ workload,
and ffmpeg plus internet when the 50 sample clips must be prepared. Steps:
  1. whisper.cpp at the commit the team measured with, built portable:
     no -march=native; one CPU backend DLL per x64 level, picked at run time.
  2. A clean Python 3.10 venv with the versions the team measured with.
  3. PyInstaller (one folder), straight from src/ (nothing is installed).
  4. Runtimes, 50 sample clips, reference CSVs and notices next to the exe.
  5. A smoke test (`whisperlite.exe doctor`), then the zip.
#>
param(
    [string]$WhisperCppCommit = "f92e1e4d",
    [string]$Python = "3.10"
)
$ErrorActionPreference = "Stop"
$repo = Resolve-Path "$PSScriptRoot\.."
$work = "$repo\packaging\build"
$dist = "$repo\packaging\dist"
$app = "$dist\whisperlite"

function Run {
    # native tools log to stderr (git, cmake, PyInstaller): judge them by exit code only
    param([string]$Exe, [string[]]$Arguments)
    $ErrorActionPreference = "Continue"
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "failed ($LASTEXITCODE): $Exe $($Arguments -join ' ')" }
}

$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$vs = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw "Visual Studio 2022 with the C++ workload is needed" }
$cmake = (Get-Command cmake -ErrorAction SilentlyContinue).Source
if (-not $cmake) { $cmake = "$vs\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe" }

New-Item -ItemType Directory -Force $work | Out-Null
if (Test-Path $app) { Remove-Item -Recurse -Force $app }

# 1. whisper.cpp, portable
$wcpp = "$work\whisper.cpp"
if (-not (Test-Path "$wcpp\.git")) { Run git @("clone", "--quiet", "https://github.com/ggml-org/whisper.cpp", $wcpp) }
Run git @("-C", $wcpp, "fetch", "--quiet", "origin")
Run git @("-C", $wcpp, "checkout", "--quiet", $WhisperCppCommit)
Run $cmake @("-S", $wcpp, "-B", "$wcpp\build", "-A", "x64", "-DGGML_NATIVE=OFF", "-DGGML_BACKEND_DL=ON",
    "-DGGML_CPU_ALL_VARIANTS=ON", "-DBUILD_SHARED_LIBS=ON", "-DWHISPER_BUILD_TESTS=OFF")
Run $cmake @("--build", "$wcpp\build", "--config", "Release", "-j", "--target", "whisper-cli")

# 2. Python environment (the bundle gets these exact versions)
$venv = "$work\venv"
$py = "$venv\Scripts\python.exe"
if (-not (Test-Path $py)) { Run uv @("venv", "--quiet", "--python", $Python, $venv) }
Run uv @("pip", "install", "--quiet", "--python", $py, "faster-whisper==1.2.1", "ctranslate2==4.8.5",
    "jiwer==4.0.0", "psutil", "pyinstaller==6.22.3", "datasets")

# 3. PyInstaller, from src/
Run $py @("-m", "PyInstaller", "--noconfirm", "--clean", "--name", "whisperlite", "--console",
    "--distpath", $dist, "--workpath", "$work\pyinstaller", "--specpath", "$work",
    "--paths", "$repo\src", "--add-data", "$repo\src\whisperlite\gui.html;whisperlite",
    "--collect-data", "faster_whisper", "--collect-binaries", "ctranslate2",
    "--copy-metadata", "faster-whisper", "--copy-metadata", "ctranslate2", "--copy-metadata", "jiwer",
    "--hidden-import", "whisperlite.runners.faster_whisper", "--hidden-import", "whisperlite.runners.whisper_cpp",
    # datasets is in the venv only to prepare the samples; keep it and its
    # pandas/pyarrow out of the bundle (about 95MB)
    "--exclude-module", "datasets", "--exclude-module", "pandas", "--exclude-module", "pyarrow",
    "--exclude-module", "torch", "--exclude-module", "whisper",
    "--exclude-module", "matplotlib", "$repo\packaging\entry.py")

# 4. next to the exe
New-Item -ItemType Directory -Force "$app\whisper-cpp", "$app\results", "$app\data" | Out-Null
Copy-Item "$wcpp\build\bin\Release\*.exe", "$wcpp\build\bin\Release\*.dll" "$app\whisper-cpp\"
$redist = Get-ChildItem "$vs\VC\Redist\MSVC\14.*\x64" -Directory | Sort-Object Name | Select-Object -Last 1
$crt = Get-ChildItem $redist.FullName -Directory -Filter "Microsoft.VC14*.CRT" | Select-Object -First 1
$omp = Get-ChildItem $redist.FullName -Directory -Filter "Microsoft.VC14*.OpenMP" | Select-Object -First 1
foreach ($dll in "$($crt.FullName)\msvcp140.dll", "$($crt.FullName)\vcruntime140.dll",
        "$($crt.FullName)\vcruntime140_1.dll", "$($omp.FullName)\vcomp140.dll") {
    Copy-Item $dll "$app\whisper-cpp\"
}
Copy-Item "$wcpp\LICENSE" "$app\whisper-cpp\LICENSE-whisper.cpp.txt"

$sample = "$repo\data\pilot"
if (-not (Test-Path "$sample\manifest.csv")) {
    # same 50 clips as the GUI and the recommendation check
    $env:PYTHONPATH = "$repo\src"
    Run $py @("-m", "whisperlite.cli", "prepare-data", "--out", $sample, "--limit", "50", "--stride", "9")
}
Copy-Item -Recurse $sample "$app\data\pilot"
# the team's full runs: the GUI takes the worst CER over its CPU family (app.REFERENCES)
Copy-Item "$repo\results\bench_*.csv" "$app\results\"
Copy-Item "$repo\LICENSE" "$app\LICENSE.txt"
Copy-Item "$repo\packaging\NOTICE.txt" "$app\NOTICE.txt"

# 5. smoke test, then zip
Run "$app\whisperlite.exe" @("doctor")
$zip = "$dist\whisperlite-win-x64.zip"
if (Test-Path $zip) { Remove-Item $zip }
Push-Location $dist
# Windows' own bsdtar: the GNU tar that Git puts on PATH cannot write zip
try { Run "$env:SystemRoot\System32\tar.exe" @("-a", "-cf", $zip, "whisperlite") } finally { Pop-Location }
"{0}: {1:N0} MB" -f $zip, ((Get-Item $zip).Length / 1MB)
