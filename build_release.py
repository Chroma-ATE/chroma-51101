"""Build a numbered TC Logger release (and optionally a local copy for this PC).

Usage (from the Source Code folder):
    .venv\\Scripts\\python.exe build_release.py            # release only
    .venv\\Scripts\\python.exe build_release.py --local    # release + local copy

The version comes from tclogger/__init__.py. Bump it there first.

Creates, next to "Source Code":
    Releases\\TC Logger Release v<ver>\\TCLogger\\...      distribution folder
    Releases\\TC Logger Release v<ver>\\TCLogger_v<ver>.zip
    TC Logger v<ver> - Local (This PC)\\TCLogger\\...      with --local

An existing release or local folder is never overwritten, so recordings in
an older local copy's _internal\\Data are not touched.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parent
ROOT = SRC.parent
PY = SRC / ".venv" / "Scripts" / "python.exe"
EXCLUDES = ["tkinter", "matplotlib", "PySide6.QtWebEngineCore", "PySide6.QtQml",
            "PySide6.QtQuick", "PySide6.Qt3DCore", "PySide6.QtMultimedia"]


def version() -> str:
    text = (SRC / "tclogger" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__\s*=\s*"([^"]+)"', text).group(1)


def run(cmd: list[str]) -> None:
    print(">", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], cwd=SRC, check=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--local", action="store_true", help="also create the local copy for this PC")
    args = ap.parse_args()

    ver = version()
    rel_dir = ROOT / "Releases" / f"TC Logger Release v{ver}"
    local_dir = ROOT / f"TC Logger v{ver} - Local (This PC)"
    print(f"TC Logger v{ver}")
    if rel_dir.exists():
        print(f"STOP: {rel_dir} already exists. Bump the version in tclogger/__init__.py "
              "or delete that folder yourself.")
        return 1
    if args.local and local_dir.exists():
        print(f"STOP: {local_dir} already exists (it may hold recordings).")
        return 1

    run([PY, "-m", "unittest", "discover", "-s", "tests", "-t", "."])

    with tempfile.TemporaryDirectory() as work:
        cmd = [PY, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--onedir",
               "--name", "TCLogger", "--distpath", rel_dir,
               "--workpath", Path(work) / "build", "--specpath", work]
        for m in EXCLUDES:
            cmd += ["--exclude-module", m]
        run(cmd + ["run.py"])

    app = rel_dir / "TCLogger"
    internal = app / "_internal"
    (internal / "Data").mkdir()
    shutil.copytree(SRC / "Reference", internal / "Reference")
    readme = (SRC / "packaging" / "README.txt").read_text(encoding="utf-8-sig")
    (app / "README.txt").write_text(readme.replace("{VERSION}", ver), encoding="utf-8-sig")

    zip_base = rel_dir / f"TCLogger_v{ver}"
    shutil.make_archive(str(zip_base), "zip", root_dir=rel_dir, base_dir="TCLogger")
    # make_archive skips empty folders; add the empty Data folder entry explicitly
    import zipfile
    with zipfile.ZipFile(f"{zip_base}.zip", "a") as z:
        if "TCLogger/_internal/Data/" not in z.namelist():
            z.writestr("TCLogger/_internal/Data/", "")
    print(f"Release: {rel_dir}")

    if args.local:
        shutil.copytree(app, local_dir / "TCLogger")
        print(f"Local copy: {local_dir}\\TCLogger\\TCLogger.exe")
        older = sorted(p.name for p in ROOT.glob("TC Logger v* - Local (This PC)") if p != local_dir)
        if older:
            print("Older local copies (their _internal\\Data recordings are untouched):")
            for n in older:
                print("   ", n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
