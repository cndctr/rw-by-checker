#!/usr/bin/env python3
"""Build a standalone single-file executable with PyInstaller.

Produces ``dist/rw-by-checker`` (``dist/rw-by-checker.exe`` on Windows):
one file, no Python interpreter required on the target machine, with
``rw_by_checker/data`` (cities.csv, presets.json) and certifi's CA
bundle embedded.

PyInstaller does not cross-compile: run this on the OS you want to
ship (Windows -> .exe, Linux -> Linux binary, macOS -> macOS binary).

Usage:
    uv sync --group dev
    uv run --group dev python build_exe.py
"""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "rw-by-checker"


def main() -> int:
    if shutil.which("pyinstaller") is None and not _module_available("PyInstaller"):
        print(
            "error: PyInstaller not found. Install build deps first:\n"
            "  uv sync --group dev\n"
            "  uv run --group dev python build_exe.py",
            file=sys.stderr,
        )
        return 1

    sep = ";" if sys.platform == "win32" else ":"
    data_src = ROOT / "rw_by_checker" / "data"
    exe_name = f"{NAME}.exe" if sys.platform == "win32" else NAME
    out = ROOT / "dist" / exe_name

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--console",  # CLI tool; a windowed exe would hide stdout errors
        "--name",
        NAME,
        # No UPX: compressed stubs trigger antivirus false positives.
        "--noupx",
        # Bundle the CSV/JSON presets next to the package code so
        # cli._resolve_data_dir() finds them under sys._MEIPASS.
        f"--add-data={data_src}{sep}rw_by_checker/data",
        # requests verifies TLS against certifi's bundle by default.
        "--collect-data",
        "certifi",
        "--distpath",
        str(ROOT / "dist"),
        "--workpath",
        str(ROOT / "build" / "pyinstaller"),
        "--specpath",
        str(ROOT / "build" / "pyinstaller"),
        str(ROOT / "rw_by_checker" / "cli.py"),
    ]
    print("+", " ".join(cmd), flush=True)
    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode != 0:
        return result.returncode

    if not out.is_file():
        print(f"error: build finished but {out} missing", file=sys.stderr)
        return 1
    print(f"\nBuilt: {out} ({out.stat().st_size / 1_000_000:.1f} MB)")
    return 0


def _module_available(name: str) -> bool:
    import importlib.util

    return importlib.util.find_spec(name) is not None


if __name__ == "__main__":
    raise SystemExit(main())
