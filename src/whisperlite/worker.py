"""Runs one configuration in its own process so its peak memory is isolated.

Usage (called by measure.py): python -m whisperlite.worker job.json result.json
"""

import json
import os
import sys
import time

from .configs import DECODING
from .data import load_manifest
from .runners import get_runner


def write_progress(path, done, total, audio_done) -> None:
    """Progress for the parent: written to a temp file and renamed, so a reader
    never sees half a file. Written outside the timed part of each file."""
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"done": done, "total": total, "audio_done": audio_done}, f)
    # On Windows the rename fails while the parent has the file open to read
    # it. Progress is only for the screen, so retry briefly, then skip this
    # update rather than fail the measurement; the next file writes it again.
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.01 * (attempt + 1))


def run(job: dict) -> dict:
    items = load_manifest(job["manifest"])
    if job.get("limit"):
        items = items[: job["limit"]]
    progress = job.get("progress")
    runner = get_runner(job["runner"])

    start = time.perf_counter()
    runner.load(job["model"], job["precision"], job["threads"], DECODING)
    load_seconds = time.perf_counter() - start

    results = []
    audio_done = 0.0
    for n, item in enumerate(items, 1):
        start = time.perf_counter()
        hyp = runner.transcribe(item["wav"])
        seconds = runner.last_transcribe_seconds()
        if seconds is None:
            seconds = time.perf_counter() - start
        results.append({"id": item["id"], "seconds": seconds, "hyp": hyp})
        audio_done += item["duration"]
        if progress:
            write_progress(progress, n, len(items), audio_done)
    return {"load_seconds": load_seconds, "items": results}


def main(argv=None):
    job_path, out_path = (argv or sys.argv[1:])[:2]
    with open(job_path, encoding="utf-8") as f:
        job = json.load(f)
    result = run(job)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False)


if __name__ == "__main__":
    main()
