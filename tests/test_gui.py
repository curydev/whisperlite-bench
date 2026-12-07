import csv
import json
import threading
import urllib.error
import urllib.request

import pytest

from whisperlite import app, doctor
from whisperlite.configs import Config
from whisperlite.measure import measure, read_rows
from whisperlite.recommend import recommend


def test_measure_reports_progress_and_limit(manifest, monkeypatch):
    monkeypatch.setenv("WHISPERLITE_DUMMY_DELAY", "0.3")
    seen = []
    r = measure(Config("dummy", "tiny", "fp32"), manifest, threads=1, limit=1,
                on_progress=lambda *p: seen.append(p), poll=0.05)
    assert r["error"] == "" and r["n_files"] == 1
    assert seen and seen[-1] == (1, 1, 2.0)


def test_write_progress_survives_locked_file(tmp_path, monkeypatch):
    # Windows refuses the rename while the parent reads the file: retry, then skip
    from whisperlite import worker

    path = tmp_path / "progress.json"
    calls = []

    def locked(src, dst):
        calls.append(dst)
        if len(calls) < 3:
            raise PermissionError(5, "Access is denied")
        real_replace(src, dst)

    real_replace = worker.os.replace
    monkeypatch.setattr(worker.os, "replace", locked)
    monkeypatch.setattr(worker.time, "sleep", lambda s: None)
    worker.write_progress(path, 1, 2, 3.0)
    assert json.loads(path.read_text()) == {"done": 1, "total": 2, "audio_done": 3.0}

    def always_locked(src, dst):
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr(worker.os, "replace", always_locked)
    worker.write_progress(path, 2, 2, 6.0)  # must not raise
    assert json.loads(path.read_text())["done"] == 1


def test_measure_cancel_kills_worker(manifest, monkeypatch):
    monkeypatch.setenv("WHISPERLITE_DUMMY_DELAY", "5")
    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()
    r = measure(Config("dummy", "tiny", "fp32"), manifest, threads=1, cancel=cancel, poll=0.05)
    assert r["error"] == "cancelled"


def test_recommend_rtf_margin():
    bench = [{"runner": "faster", "model": "small", "precision": "int8", "cer": "0.1", "rtf": "1", "peak_ram_mb": "1"}]
    quick = [{"runner": "faster", "model": "small", "precision": "int8", "rtf": "0.48", "peak_ram_mb": "900"}]
    assert recommend(bench, quick, 0.15, 0.5)[0] is not None
    best, cands = recommend(bench, quick, 0.15, 0.5, rtf_margin=0.1)
    assert best is None and "여유" in cands[0].rejected[0]


def test_recommend_rejects_cer_breakdown_on_this_pc():
    # a 50-clip run scores below the team's CER when it works, far above when it loops
    bench = [{"runner": "faster", "model": "tiny", "precision": "int8", "cer": "0.21", "rtf": "1", "peak_ram_mb": "1"}]
    ok = [{"runner": "faster", "model": "tiny", "precision": "int8", "rtf": "0.05", "cer": "0.19", "peak_ram_mb": "1"}]
    loops = [dict(ok[0], cer="0.49")]
    assert recommend(bench, ok, 0.3, local_cer_margin=0.02)[0] is not None
    best, cands = recommend(bench, loops, 0.3, local_cer_margin=0.02)
    assert best is None and "이 PC의 CER 0.490" in cands[0].rejected[0]
    assert recommend(bench, loops, 0.3)[0] is not None  # off unless asked (CLI recommend)


def test_merge_references_takes_worst_cer_and_median_ram(tmp_path):
    def table(name, rows):
        path = tmp_path / name
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["runner", "model", "precision", "rtf", "cer", "peak_ram_mb", "error"])
            w.writeheader()
            for r in rows:
                w.writerow(dict(zip(["runner", "model", "precision", "rtf", "cer", "peak_ram_mb", "error"], r)))
        return path

    a = table("a.csv", [("faster", "base", "int8", "0.07", "0.1706", "283", ""),
                        ("faster", "medium", "int8", "0.5", "0.0746", "1638", "")])
    b = table("b.csv", [("faster", "base", "int8", "0.08", "0.1564", "328", ""),
                        ("faster", "tiny", "int8", "", "", "200", "TypeError")])  # failed rows are skipped
    rows = {app._key(r): r for r in app.merge_references([a, b])}
    assert set(rows) == {"faster/base/int8", "faster/medium/int8"}
    assert float(rows["faster/base/int8"]["cer"]) == 0.1706
    assert float(rows["faster/base/int8"]["peak_ram_mb"]) == (283 + 328) / 2  # median
    assert rows["faster/medium/int8"]["tables"] == 1  # only in one table: still usable


def test_default_references_cover_the_cpu_family(monkeypatch):
    monkeypatch.setattr(app.platform, "machine", lambda: "AMD64")
    names = [p.name for p in app.default_references()]
    assert names == app.REFERENCES["x86"]
    monkeypatch.setattr(app.platform, "machine", lambda: "arm64")
    assert [p.name for p in app.default_references()] == app.REFERENCES["arm"]
    s = app.Session(sample="none.csv", quick_csv="q.csv", threads=1)
    assert s.reference_label() == "팀이 잰 ARM 환경 2개 중 가장 나쁜 값"


def test_doctor_package_checks(monkeypatch):
    assert doctor.check_package("no-such-package-xyz")["status"] == "fail"
    monkeypatch.setattr(doctor, "_version", lambda d: "1.0.0")
    c = doctor.check_package("faster-whisper", "faster")
    assert c["status"] == "warn" and "1.2.1" in c["detail"]
    checks = [{"runner": "whispercpp", "status": "fail"}, {"runner": "faster", "status": "warn"}]
    assert doctor.usable_runners(checks) == ["faster"]


def write_reference(path):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["runner", "model", "precision", "rtf", "cer", "peak_ram_mb", "error"])
        w.writeheader()
        w.writerow({"runner": "dummy", "model": "tiny", "precision": "fp32", "rtf": "0.1", "cer": "0.2", "peak_ram_mb": "10"})
        w.writerow({"runner": "dummy", "model": "base", "precision": "fp32", "rtf": "0.2", "cer": "0.09", "peak_ram_mb": "10"})


@pytest.fixture
def session(manifest, tmp_path, monkeypatch):
    monkeypatch.setenv("WHISPERLITE_DUMMY_DELAY", "0.05")
    monkeypatch.setattr(app, "all_configs", lambda runners, models: [
        Config("dummy", "tiny", "fp32"), Config("dummy", "base", "fp32")])
    monkeypatch.setattr(doctor, "run_checks", lambda: [{"name": "x", "status": "ok", "runner": None, "detail": ""}])
    ref = tmp_path / "ref.csv"
    write_reference(ref)
    return app.Session(reference=ref, sample=manifest, quick_csv=tmp_path / "quick.csv",
                       threads=1, runners=["dummy"], trial_files=1)


def test_session_trial_measure_recommend(session):
    session.start("balanced", "none")  # max CER 0.10: only base qualifies
    session.wait(30)
    s = session.snapshot()
    assert s["phase"] == "done", s["error"]
    assert s["result"]["best"] == "dummy/base/fp32"
    assert [c["key"] for c in s["result"]["candidates"]] == ["dummy/base/fp32"]
    assert len(read_rows(session.quick_csv)) == 1

    session.start("balanced", "none")  # second run reuses the saved row
    session.wait(30)
    assert len(read_rows(session.quick_csv)) == 1
    assert any("다시 재지 않습니다" in line for line in session.snapshot()["log"])


def test_session_no_candidates(session):
    session.start("accurate", "none")  # max CER 0.08: nothing qualifies
    session.wait(30)
    s = session.snapshot()
    assert s["phase"] == "error" and "후보" in s["error"]


def test_gui_server(session):
    from whisperlite.gui import serve

    server, url = serve(session, open_browser=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert "WhisperLite" in urllib.request.urlopen(url).read().decode("utf-8")
        state = json.load(urllib.request.urlopen(url + "api/state"))
        assert state["phase"] in ("idle", "ready") and "accuracy" in state["choices"]

        form = urllib.request.Request(url + "api/start", data=b"accuracy=fast", method="POST",
                                      headers={"Content-Type": "application/x-www-form-urlencoded"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(form)
        assert e.value.code == 403

        other = urllib.request.Request(url + "api/state", headers={"Host": "evil.example"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(other)
        assert e.value.code == 403
    finally:
        server.shutdown()
        server.server_close()


def test_available_memory_uses_macos_level(monkeypatch):
    from collections import namedtuple

    from whisperlite import sysinfo

    vm = namedtuple("vm", "total available")(8 * 2**30, 1 * 2**30)
    monkeypatch.setattr(sysinfo.psutil, "virtual_memory", lambda: vm)
    monkeypatch.setattr(sysinfo, "cgroup_memory_limit", lambda: None)
    monkeypatch.setattr(sysinfo.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(sysinfo, "macos_memory_level", lambda: 0.5)
    assert sysinfo.available_memory() == 4 * 2**30
    monkeypatch.setattr(sysinfo, "macos_memory_level", lambda: 0.05)  # never below psutil
    assert sysinfo.available_memory() == 1 * 2**30
    monkeypatch.setattr(sysinfo.platform, "system", lambda: "Linux")
    monkeypatch.setattr(sysinfo, "macos_memory_level", lambda: 0.5)
    assert sysinfo.available_memory() == 1 * 2**30


def test_session_lists_configs_too_big_for_memory(session, monkeypatch):
    from whisperlite import sysinfo

    monkeypatch.setattr(sysinfo, "available_memory", lambda: 5 * 2**20)  # 5MB: nothing fits
    session.start("fast", "none")
    session.wait(30)
    assert session.too_big and "메모리가 모자라 제외" in "\n".join(session.snapshot()["log"])


def test_project_root_and_docker_quick_name(tmp_path, monkeypatch):
    from whisperlite import sysinfo

    monkeypatch.setenv("WHISPERLITE_ROOT", str(tmp_path))
    assert app.project_root() == tmp_path.resolve()
    monkeypatch.delenv("WHISPERLITE_ROOT")
    assert (app.project_root() / "pyproject.toml").exists()  # source checkout
    monkeypatch.setattr(sysinfo, "in_docker", lambda: True)
    assert app.Session().quick_csv.name.endswith("_docker_gui.csv")


def test_gui_server_on_all_interfaces_still_checks_host(session):
    from whisperlite.gui import serve

    server, url = serve(session, open_browser=False, host="0.0.0.0")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert json.load(urllib.request.urlopen(url + "api/state"))["choices"]
        other = urllib.request.Request(url + "api/state", headers={"Host": "192.168.0.9"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(other)
        assert e.value.code == 403
    finally:
        server.shutdown()
        server.server_close()
