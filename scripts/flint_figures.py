"""Flint specs for the README figures speedup.png and rtf_vs_cer.png.

Run from the repository root, then render each spec with Flint Chart:

    python scripts/flint_figures.py results/figures
    npx -y -p flint-chart-mcp@1.2.1 flint-chart results/figures/speedup.json --format png --scale 2 -o results/figures/speedup.png
    npx -y -p flint-chart-mcp@1.2.1 flint-chart results/figures/rtf_vs_cer.json --format png --scale 2 -o results/figures/rtf_vs_cer.png

docker_vs_native.png (Mac and 5700X3D only) is not generated here.
"""
import csv, json, sys
from pathlib import Path
out = Path(sys.argv[1])
ENVS = [  # (csv, device, mode)
    ("bench_macbookair-m3.csv", "맥북에어 M3", "직접 실행"),
    ("bench_macbookair-m3_docker.csv", "맥북에어 M3", "Docker"),
    ("bench_amd-5700x3d-desktop.csv", "Ryzen 7 5700X3D", "직접 실행"),
    ("bench_amd-5700x3d-desktop_docker.csv", "Ryzen 7 5700X3D", "Docker"),
    ("bench_DESKTOP-0111OH2_docker.csv", "i5-10210U", "Docker"),
    ("bench_desktop-8afclth.csv", "Ryzen 5 5600X", "직접 실행"),
]
NAME = {"openai": "openai (원본)", "faster": "faster-whisper", "whispercpp": "whisper.cpp"}
MODELS = ["tiny", "base", "small", "medium"]
speed, scatter = [], []
for name, device, mode in ENVS:
    rows = [r for r in csv.DictReader(open(Path("results") / name, encoding="utf-8")) if not r["error"]]
    env = f"{device} · {mode}"
    base = {r["model"]: float(r["rtf"]) for r in rows if r["runner"] == "openai"}
    for r in rows:
        impl = f"{NAME[r['runner']]} {r['precision'].upper()}"
        scatter.append({"RTF": float(r["rtf"]), "CER": float(r["cer"]), "구현·정밀도": impl, "실행 방식": mode, "환경": env, "모델": r["model"]})
        if r["runner"] != "openai" and r["model"] in base:
            speed.append({"환경": env, "모델": r["model"], "구현·정밀도": impl, "원본 대비 속도 배율": round(base[r["model"]] / float(r["rtf"]), 3)})
impl_order = json.dumps(["faster-whisper FP32", "faster-whisper INT8", "whisper.cpp F16", "whisper.cpp Q8_0"], ensure_ascii=False)
env_order = json.dumps([f"{d} · {m}" for _, d, m in ENVS], ensure_ascii=False)
(out / "speedup.json").write_text(json.dumps({
    "data": {"values": speed},
    "semantic_types": {"환경": "Category", "모델": "Category", "구현·정밀도": "Category", "원본 대비 속도 배율": "Number"},
    "chart_spec": {
        "chartType": "Grouped Bar Chart",
        "title": "맥은 whisper.cpp Q8_0, x86은 base부터 faster-whisper INT8이 가장 빠르다",
        "subtitle": "같은 환경·같은 모델의 openai/whisper 대비 속도 배율(높을수록 빠름)",
        "encodings": {
            "x": {"field": "모델", "sortBy": json.dumps(MODELS)},
            "y": {"field": "원본 대비 속도 배율"},
            "group": {"field": "구현·정밀도", "sortBy": impl_order},
            "row": {"field": "환경", "sortBy": env_order},
        },
        "baseSize": {"width": 900, "height": 1300},
    },
}, ensure_ascii=False, indent=1), encoding="utf-8")
(out / "rtf_vs_cer.json").write_text(json.dumps({
    "data": {"values": scatter},
    "semantic_types": {"RTF": "Number", "CER": "Number", "구현·정밀도": "Category", "실행 방식": "Category", "환경": "Category", "모델": "Category"},
    "chart_spec": {
        "chartType": "Scatter Plot",
        "title": "모델이 클수록 정확하고 느리다; 구현은 속도만 바꾼다",
        "subtitle": f"RTF(로그 축, 왼쪽이 빠름) 대 CER, {len(ENVS)}개 환경 {len(scatter)}개 측정",
        "encodings": {
            "x": {"field": "RTF"}, "y": {"field": "CER"},
            "color": {"field": "구현·정밀도", "sortBy": json.dumps(["openai (원본) FP32"] + json.loads(impl_order), ensure_ascii=False)},
            "shape": {"field": "실행 방식", "sortBy": json.dumps(["직접 실행", "Docker"], ensure_ascii=False)},
        },
        "chartProperties": {"logScale_x": True},
        "baseSize": {"width": 900, "height": 560},
    },
}, ensure_ascii=False, indent=1), encoding="utf-8")
print(len(speed), "bars,", len(scatter), "points")
