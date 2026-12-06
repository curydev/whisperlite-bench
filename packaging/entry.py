"""Entry point of the packaged WhisperLite app (PyInstaller, one folder).

Layout next to whisperlite.exe:
  whisper-cpp/whisper-cli.exe   portable build (CPU variants loaded at run time)
  data/pilot/                   the 50 sample clips (Zeroth-Korean, CC BY 4.0)
  results/                      the team's reference CSVs; GUI results go here too
Double-click = `whisperlite gui`. The measurement worker re-runs this exe with
--whisperlite-worker (see measure.worker_command).
"""

import multiprocessing
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    multiprocessing.freeze_support()
    home = Path(sys.executable).resolve().parent
    os.environ.setdefault("WHISPERLITE_ROOT", str(home))
    cli = home / "whisper-cpp" / "whisper-cli.exe"
    if cli.is_file():
        os.environ.setdefault("WHISPER_CPP_BIN", str(cli))
    os.environ.setdefault("PYTHONUTF8", "1")

    from whisperlite.cli import main

    args = sys.argv[1:] or ["gui"]
    main(args)
