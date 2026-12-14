"""Generate (but do not install) a daily macOS job for the Docflow Snipd batch."""

import argparse
from pathlib import Path
import plistlib
import sys

LABEL = "com.domingo.docflow.snipd-sync"


def calendar_job(repo: Path, source: Path, python: Path, logs: Path, hour=9, minute=37):
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValueError("Invalid daily time")
    wrapper = repo / "bin" / "docflow.sh"
    if not wrapper.is_file() or not source.is_dir() or not python.is_file() or not logs.is_dir():
        raise ValueError("Provide the Docflow repo, an existing source and log directory, and Python.")
    return {
        "Label": LABEL,
        "WorkingDirectory": str(repo),
        # Set the interpreter explicitly; launchd may have a minimal PATH.
        "ProgramArguments": ["/bin/bash", str(wrapper), "--snipd-sync", str(source)],
        "EnvironmentVariables": {"PYTHON_BIN": str(python)},
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        "StandardOutPath": str(logs / "docflow-snipd.log"),
        "StandardErrorPath": str(logs / "docflow-snipd-error.log"),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--logs", type=Path, required=True)
    parser.add_argument("--hour", type=int, default=9)
    parser.add_argument("--minute", type=int, default=37)
    args = parser.parse_args()
    plistlib.dump(calendar_job(
        Path(__file__).resolve().parent, args.source.expanduser().resolve(),
        Path(sys.executable).absolute(), args.logs.expanduser().resolve(), args.hour, args.minute,
    ), sys.stdout.buffer)


if __name__ == "__main__":
    main()
