#!/usr/bin/env python
# build/build.py — one-command build script for AssistantCursor.exe
#
# Usage (from project root):
#   conda activate assistant-cursor
#   python build/build.py
#
# Requires:  pip install pyinstaller

import os
import subprocess
import sys

ROOT      = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SPEC_FILE = os.path.join(ROOT, "build", "assistant_cursor.spec")
DIST_DIR  = os.path.join(ROOT, "dist")
BUILD_DIR = os.path.join(ROOT, "build", "_pyinstaller")


def main():
    print("=" * 60)
    print("  Assistant Cursor — PyInstaller build")
    print("=" * 60)

    # Ensure PyInstaller is available
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("\n⚠  PyInstaller not found.  Installing…")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "pyinstaller"])

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--clean",
        "--distpath", DIST_DIR,
        "--workpath", BUILD_DIR,
        SPEC_FILE,
    ]

    print(f"\nRunning: {' '.join(cmd)}\n")
    result = subprocess.run(cmd, cwd=ROOT)

    if result.returncode == 0:
        exe_path = os.path.join(DIST_DIR, "AssistantCursor.exe")
        size_mb  = os.path.getsize(exe_path) / 1_048_576 if os.path.exists(exe_path) else 0
        print(f"\n✅  Build successful!")
        print(f"   Output : {exe_path}")
        print(f"   Size   : {size_mb:.1f} MB")
        print()
        print("First run: the app will prompt for your OpenRouter API key.")
        print(f"Config stored at: %APPDATA%\\AssistantCursor\\.env")
    else:
        print(f"\n❌  Build failed (exit code {result.returncode})")
        sys.exit(result.returncode)


if __name__ == "__main__":
    main()
