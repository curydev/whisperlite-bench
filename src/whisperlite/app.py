"""The measure-and-recommend flow behind `whisperlite gui`, without any UI.

check -> (prepare sample) -> trial on 3 files -> short measurement -> recommend.
It runs in a background thread; the UI polls snapshot() and calls cancel().
"""

import os
import platform
import statistics
import threading
import time
from pathlib import Path

from . import doctor, sysinfo
from .configs import MODEL_SIZES, all_configs
from .data import load_manifest
from .measure import append_row, hyps_path, measure, read_rows
from .recommend import _key, fits_in_memory, recommend

def project_root() -> Path:
    """Folder that holds results/ and data/. From a source checkout
    (`pip install -e .`) it is the repository; an installed package (the Docker
    image) runs from the working directory, where results/ and data/ are mounted.
    WHISPERLITE_ROOT overrides both."""
    env = os.environ.get("WHISPERLITE_ROOT")
    if env:
        return Path(env).resolve()
    source = Path(__file__).resolve().parents[2]
    if (source / "pyproject.toml").exists():
        return source
    return Path.cwd()


ROOT = project_root()

# What the reader picks, in words, and the limits behind it. CER limits sit
# just above each model size's CER in the team's results (small ~0.097,
# base ~0.15, medium ~0.075), so each choice decides the smallest model.
ACCURACY = {
    "accurate": {"label": "정확도 우선 (medium급)", "max_cer": 0.08},
    "balanced": {"label": "균형 (small급)", "max_cer": 0.10},
    "fast": {"label": "속도 우선 (base급)", "max_cer": 0.16},
}
SPEED = {
    "none": {"label": "제한 없음", "max_rtf": None},
    "realtime": {"label": "실시간 이상 (RTF 1 이하)", "max_rtf": 1.0},
    "2x": {"label": "실시간의 2배 (RTF 0.5 이하)", "max_rtf": 0.5},
    "4x": {"label": "실시간의 4배 (RTF 0.25 이하)", "max_rtf": 0.25},
}
RTF_MARGIN = 0.10  # short runs read about 9% fast (recommendation check, MacBook Air)
# A configuration whose 50-clip CER on this PC exceeds the team's (worst) CER by
# more than this is rejected: working ones score 0.008-0.04 below it, broken
# ones (tiny INT8 repetition loops) 0.27 and more above.
LOCAL_CER_MARGIN = 0.02
TRIAL_FILES = 3
SAMPLE_LIMIT, SAMPLE_STRIDE = 50, 9  # same 50 files as the recommendation check

LABEL = {"faster": "faster-whisper", "whispercpp": "whisper.cpp", "openai": "openai/whisper"}


def config_label(key):
    runner, model, precision = key.split("/")
    return f"{LABEL.get(runner, runner)} {model} {precision.upper()}"


# The team's full (457-clip) runs per CPU family. INT8 CER differs between
# machines of one family too (faster-whisper base INT8 on x86: 0.156 to 0.175),
# so no single machine's table stands for the family.
REFERENCES = {
    "arm": ["bench_macbookair-m3.csv", "bench_macbookair-m3_docker.csv"],
    "x86": ["bench_amd-5700x3d-desktop.csv", "bench_amd-5700x3d-desktop_docker.csv",
            "bench_DESKTOP-0111OH2_docker.csv", "bench_desktop-8afclth.csv"],
}


def cpu_family():
    return "arm" if platform.machine().lower() in ("arm64", "aarch64") else "x86"


def default_references():
    return [ROOT / "results" / name for name in REFERENCES[cpu_family()]
            if (ROOT / "results" / name).exists()]


def merge_references(paths):
    """One row per configuration over the given bench tables: the worst CER,
    so that a configuration counts as accurate enough only if it was on every
    machine the team measured, and the median peak RAM. RAM only decides what
    is worth measuring (this PC's own peak is measured), and the largest figure
    would be a Docker one (Linux counts it differently), which would skip
    configurations that fit. Configurations missing from a table (a laptop
    without medium) use the tables that have them."""
    seen = {}
    for path in paths:
        for r in read_rows(path):
            if r.get("error") or not r.get("cer"):
                continue
            s = seen.setdefault(_key(r), {"row": r, "cer": [], "ram": []})
            s["cer"].append(float(r["cer"]))
            if r.get("peak_ram_mb"):
                s["ram"].append(float(r["peak_ram_mb"]))
    merged = []
    for s in seen.values():
        r = s["row"]
        merged.append({"runner": r["runner"], "model": r["model"], "precision": r["precision"], "rtf": r["rtf"],
                       "cer": str(max(s["cer"])), "error": "", "tables": len(s["cer"]),
                       "peak_ram_mb": str(statistics.median(s["ram"])) if s["ram"] else ""})
    return merged


def default_sample():
    return ROOT / "data" / "pilot" / "manifest.csv"


class Session:
    def __init__(self, reference=None, sample=None, quick_csv=None, threads=None,
                 runners=("faster", "whispercpp"), trial_files=TRIAL_FILES):
        if reference is None:
            reference = default_references()
        elif isinstance(reference, (str, Path)):
            reference = [reference]
        self.references = [Path(p) for p in reference]
        self.sample = Path(sample or default_sample())
        host = sysinfo.hostname().split(".")[0] or "host"
        # Docker and native runs on one PC differ a lot in speed: never mix them
        suffix = "_docker" if sysinfo.in_docker() else ""
        self.quick_csv = Path(quick_csv or ROOT / "results" / f"quick_{host}{suffix}_gui.csv")
        self.threads = threads or sysinfo.default_threads()
        self.runners = list(runners)
        self.trial_files = trial_files
        self.too_big = []
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread = None
        self._state = {"phase": "idle", "log": [], "checks": [], "system": {},
                       "progress": None, "result": None, "error": None}

    # --- state shared with the UI -------------------------------------------
    def snapshot(self):
        with self._lock:
            s = dict(self._state)
            s["log"] = list(s["log"][-200:])
            s["sample_ready"] = self.sample.exists()
            s["busy"] = self.busy()
            s["choices"] = {"accuracy": ACCURACY, "speed": SPEED}
            return s

    def _set(self, **kw):
        with self._lock:
            self._state.update(kw)

    def _log(self, text):
        with self._lock:
            self._state["log"].append(f"{time.strftime('%H:%M:%S')} {text}")

    def busy(self):
        return self._thread is not None and self._thread.is_alive()

    def _run(self, target, *args):
        if self.busy():
            raise RuntimeError("이미 실행 중입니다")
        self._cancel.clear()
        self._thread = threading.Thread(target=self._guard, args=(target, *args), daemon=True)
        self._thread.start()

    def _guard(self, target, *args):
        try:
            target(*args)
        except Exception as e:  # shown on screen instead of killing the thread silently
            self._set(phase="error", error=f"{type(e).__name__}: {e}")
            self._log(f"오류: {e}")

    def cancel(self):
        self._cancel.set()

    def wait(self, timeout=None):
        if self._thread:
            self._thread.join(timeout)

    # --- steps --------------------------------------------------------------
    def check(self):
        checks = doctor.run_checks()
        info = sysinfo.collect()
        info["threads"] = self.threads
        info["reference"] = [p.name for p in self.references]
        info["reference_label"] = self.reference_label()
        info["reference_summary"] = self.reference_summary()
        problems = [c for c in checks if c["status"] == "fail"]
        self._set(checks=checks, system=info, phase="ready" if self.usable(checks) else "error",
                  error=None if self.usable(checks) else "faster-whisper와 whisper.cpp를 모두 쓸 수 없습니다")
        self._log(f"환경 확인: 문제 {len(problems)}개")
        return checks

    def reference_rows(self):
        return merge_references(self.references)

    def reference_label(self):
        n = len(self.references)
        if n == 1:
            return f"{self.references[0].name} 측정값"
        names = {p.name for p in self.references}
        family = next((f.upper() for f, files in REFERENCES.items() if names <= set(files)), None)
        return f"팀이 잰 {family} 환경 {n}개 중 가장 나쁜 값" if family else f"측정표 {n}개 중 가장 나쁜 값"

    def reference_summary(self):
        """CER and memory range per model size among the configs that can be
        recommended, so the screen can show what each accuracy step means."""
        try:
            rows = self.reference_rows()
        except OSError:
            return []
        out = []
        for model in MODEL_SIZES:
            sel = [r for r in rows if r.get("model") == model and r.get("runner") in self.runners
                   and r.get("cer") and not r.get("error")]
            if not sel:
                continue
            cer = [float(r["cer"]) for r in sel]
            ram = [float(r["peak_ram_mb"]) for r in sel if r.get("peak_ram_mb")]
            out.append({"model": model, "configs": len(sel), "cer_min": min(cer), "cer_max": max(cer),
                        "ram_min": min(ram) if ram else None, "ram_max": max(ram) if ram else None})
        return out

    def usable(self, checks):
        return doctor.usable_runners(checks, self.runners)

    def prepare_sample(self):
        self._run(self._prepare_sample)

    def _prepare_sample(self):
        from .data import prepare

        self._set(phase="preparing", error=None)
        self._log(f"샘플 음성 {SAMPLE_LIMIT}개를 준비합니다 (Zeroth-Korean 테스트셋에서 {SAMPLE_STRIDE}개마다 1개)")
        try:
            prepare(self.sample.parent, SAMPLE_LIMIT, SAMPLE_STRIDE)
        except ImportError:
            raise RuntimeError("샘플을 받으려면 datasets 패키지가 필요합니다: pip install datasets")
        self._log("샘플 준비 완료")
        self._set(phase="ready")

    def start(self, accuracy="balanced", speed="none"):
        if accuracy not in ACCURACY or speed not in SPEED:
            raise ValueError("알 수 없는 선택입니다")
        self._run(self._measure_and_recommend, accuracy, speed)

    def candidates(self, reference_rows, runners, max_cer):
        """Configs worth measuring: the runner works, the reference CER can meet
        the limit, and the model fits in free memory."""
        cer = {_key(r): float(r["cer"]) for r in reference_rows if r.get("cer") and not r.get("error")}
        configs = [c for c in all_configs(runners, MODEL_SIZES) if c.key in cer and cer[c.key] <= max_cer]
        available_mb = sysinfo.available_memory() / 2**20
        fit = fits_in_memory(configs, reference_rows, available_mb)
        self.too_big = [c for c in configs if c not in fit]
        return fit, available_mb

    def _measure_and_recommend(self, accuracy, speed):
        max_cer = ACCURACY[accuracy]["max_cer"]
        max_rtf = SPEED[speed]["max_rtf"]
        self._set(phase="checking", error=None, result=None, progress=None)
        checks = self.check()
        runners = self.usable(checks)
        if not runners:
            return
        if not self.sample.exists():
            raise RuntimeError("샘플 음성이 없습니다. '샘플 준비'를 먼저 누르세요")
        reference = self.reference_rows()
        configs, available_mb = self.candidates(reference, runners, max_cer)
        self._log(f"후보 {len(configs)}개 (허용 CER {max_cer}, 사용 가능 메모리 {available_mb:.0f}MB)")
        if self.too_big:
            self._log("메모리가 모자라 제외: " + ", ".join(config_label(c.key) for c in self.too_big))
        if not configs:
            raise RuntimeError("조건에 맞는 후보가 없습니다. 정확도 기준을 낮춰 보세요")

        configs = self._trial(configs)
        if self._cancel.is_set():
            return self._cancelled()
        if not configs:
            raise RuntimeError("시험 측정에서 모든 후보가 실패했습니다. 로그를 확인하세요")

        rows = self._measure(configs)
        if self._cancel.is_set():
            return self._cancelled()

        best, cands = recommend(reference, rows, max_cer, max_rtf, available_mb, RTF_MARGIN,
                                local_cer_margin=LOCAL_CER_MARGIN)
        table = [{"key": c.key, "label": config_label(c.key), "rtf": c.rtf, "cer": c.cer,
                  "local_cer": c.local_cer, "ram_mb": c.peak_ram_mb, "best": c is best,
                  "note": ", ".join(c.rejected)}
                 for c in cands]
        for c in cands:
            if c.local_cer is not None and c.local_cer > c.cer + LOCAL_CER_MARGIN:
                self._log(f"제외: {config_label(c.key)}, 이 PC의 CER {c.local_cer:.3f}이 팀 측정 {c.cer:.3f}보다 "
                          "크게 높습니다")
        failed = [{"key": _key(r), "label": config_label(_key(r)), "error": r["error"]}
                  for r in rows if r.get("error")]
        self._set(phase="done", progress=None, result={
            "best": best.key if best else None,
            "best_label": config_label(best.key) if best else None,
            "accuracy": ACCURACY[accuracy]["label"], "speed": SPEED[speed]["label"],
            "max_cer": max_cer, "max_rtf": max_rtf, "rtf_margin": RTF_MARGIN,
            "candidates": table, "failed": failed, "quick_csv": str(self.quick_csv),
            "too_big": [config_label(c.key) for c in self.too_big],
        })
        self._log(f"추천: {config_label(best.key)}" if best else "조건을 모두 만족하는 설정이 없습니다")

    def _cancelled(self):
        self._set(phase="cancelled", progress=None)
        self._log("취소했습니다")

    def _trial(self, configs):
        """Run the smallest model of each runner and precision on a few files,
        so a broken install shows up in seconds rather than after an hour."""
        groups = {}
        for c in configs:
            groups.setdefault((c.runner, c.precision), []).append(c)
        keep = []
        self._set(phase="trial")
        for i, ((runner, precision), group) in enumerate(groups.items(), 1):
            if self._cancel.is_set():
                return []
            c = min(group, key=lambda c: MODEL_SIZES.index(c.model))
            self._set(progress={"stage": "trial", "current": config_label(c.key),
                                "step": i, "steps": len(groups), "percent": None, "eta_seconds": None})
            self._log(f"시험 측정 {config_label(c.key)} ({self.trial_files}개 파일)")
            row = measure(c, self.sample, self.threads, limit=self.trial_files, cancel=self._cancel)
            if row["error"]:
                if self._cancel.is_set():
                    return []
                self._log(f"  실패, {LABEL[runner]} {precision.upper()} 제외: {row['error']}")
            else:
                self._log(f"  정상 (RTF {row['rtf']})")
                keep += group
        return [c for c in configs if c in keep]

    def _measure(self, configs):
        items = load_manifest(self.sample)
        sample_audio = sum(i["duration"] for i in items)
        done = {}
        if self.quick_csv.exists():
            done = {_key(r): r for r in read_rows(self.quick_csv)
                    if not r.get("error") and int(r.get("n_files") or 0) == len(items)}
        todo = [c for c in configs if c.key not in done]
        if len(todo) < len(configs):
            self._log(f"이전에 잰 {len(configs) - len(todo)}개는 다시 재지 않습니다 ({self.quick_csv.name})")
        total_audio = sample_audio * len(todo)
        started = time.monotonic()
        rows = [done[c.key] for c in configs if c.key in done]
        self._set(phase="measuring")
        for i, c in enumerate(todo):
            if self._cancel.is_set():
                break
            base = sample_audio * i

            def progress(done_files, total_files, audio_done, c=c, i=i, base=base):
                finished = base + audio_done
                elapsed = time.monotonic() - started
                eta = elapsed / finished * (total_audio - finished) if finished else None
                self._set(progress={"stage": "measure", "current": config_label(c.key),
                                    "step": i + 1, "steps": len(todo),
                                    "files": done_files, "files_total": total_files,
                                    "percent": round(100 * finished / total_audio, 1),
                                    "eta_seconds": round(eta) if eta is not None else None})

            progress(0, len(items), 0.0)
            self._log(f"측정 {i + 1}/{len(todo)}: {config_label(c.key)}")
            row = measure(c, self.sample, self.threads, save_hyps=hyps_path(self.quick_csv, c),
                          on_progress=progress, cancel=self._cancel)
            if self._cancel.is_set():
                break
            append_row(self.quick_csv, row)
            rows.append(row)
            self._log(f"  {row['error'] or 'RTF %s, 메모리 %sMB' % (row['rtf'], row['peak_ram_mb'])}")
        return rows
