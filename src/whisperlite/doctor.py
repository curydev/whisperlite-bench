"""Environment check before measuring: are the runners installed, at the
versions the team measured with, and is there room for models?

Each check is a dict {name, status, detail, runner}; status is "ok", "warn"
(runs, but results may not be comparable) or "fail" (that runner cannot run).
"""

import os
import shutil
import sys
from importlib import metadata
from pathlib import Path

from . import sysinfo

# versions the team's reference results were measured with (Docker image and
# both native setups). Other versions run, but are not the same experiment.
PINNED = {
    "faster-whisper": "1.2.1",
    "ctranslate2": "4.8.5",
    "jiwer": "4.0.0",
}
MIN_FREE_GB = 5  # tiny..medium models of faster-whisper and whisper.cpp


def _version(dist):
    try:
        return metadata.version(dist)
    except metadata.PackageNotFoundError:
        return None


def check_python():
    v = sys.version_info
    ok = v >= (3, 9)
    detail = f"{v.major}.{v.minor}.{v.micro}"
    if ok and (v.major, v.minor) != (3, 10):
        return {"name": "Python", "status": "warn", "runner": None,
                "detail": f"{detail} (팀 측정은 3.10)"}
    return {"name": "Python", "status": "ok" if ok else "fail", "runner": None, "detail": detail}


def check_package(dist, runner=None, pinned=PINNED):
    found = _version(dist)
    want = pinned.get(dist)
    if found is None:
        return {"name": dist, "status": "fail", "runner": runner,
                "detail": f"설치 안 됨 (pip install {dist}{'==' + want if want else ''})"}
    if want and found != want:
        return {"name": dist, "status": "warn", "runner": runner,
                "detail": f"{found} (팀 측정은 {want}, 결과가 다를 수 있음)"}
    return {"name": dist, "status": "ok", "runner": runner, "detail": found}


def whisper_cli_path():
    binary = os.environ.get("WHISPER_CPP_BIN", "whisper-cli")
    if os.path.sep in binary or (os.path.altsep and os.path.altsep in binary):
        return binary if Path(binary).is_file() else None
    return shutil.which(binary)


def check_whisper_cli():
    path = whisper_cli_path()
    if not path:
        return {"name": "whisper-cli", "status": "fail", "runner": "whispercpp",
                "detail": "찾을 수 없음 (WHISPER_CPP_BIN에 경로 지정)"}
    return {"name": "whisper-cli", "status": "ok", "runner": "whispercpp", "detail": path}


def check_ffmpeg():
    path = shutil.which("ffmpeg")
    if not path:
        return {"name": "ffmpeg", "status": "warn", "runner": None,
                "detail": "없음 (샘플 음성을 새로 준비할 때만 필요)"}
    return {"name": "ffmpeg", "status": "ok", "runner": None, "detail": path}


def check_disk(path=None):
    path = Path(path or Path.home())
    free_gb = shutil.disk_usage(path).free / 2**30
    status = "ok" if free_gb >= MIN_FREE_GB else "warn"
    detail = f"{free_gb:.1f}GB 남음"
    if status == "warn":
        detail += f" (모델을 받으려면 {MIN_FREE_GB}GB 이상 권장)"
    return {"name": "디스크", "status": status, "runner": None, "detail": detail}


def check_memory():
    avail = sysinfo.available_memory() / 2**30
    status = "ok" if avail >= 2 else "warn"
    detail = f"{avail:.1f}GB 사용 가능"
    if status == "warn":
        detail += " (small 이상은 제외될 수 있음)"
    return {"name": "메모리", "status": status, "runner": None, "detail": detail}


def run_checks():
    return [
        check_python(),
        check_package("faster-whisper", "faster"),
        check_package("ctranslate2", "faster"),
        check_whisper_cli(),
        check_package("jiwer"),
        check_ffmpeg(),
        check_disk(),
        check_memory(),
    ]


def usable_runners(checks, runners=("faster", "whispercpp")):
    """Runners with no failing check."""
    failed = {c["runner"] for c in checks if c["status"] == "fail"}
    return [r for r in runners if r not in failed]
