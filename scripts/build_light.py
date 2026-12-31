#!/usr/bin/env python3
"""Builds a small app that uses the Python 3 already on the Mac. Works on any system.

  python3 scripts/build_light.py     makes dist/Folder_Ferry_light.zip
"""
import plistlib, shutil, sys, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))
from info import NAME, PLIST

LAUNCHER = r'''#!/bin/bash
# Finds Python 3 and starts the app. Uses exec so macOS ties permissions to this app.
RES="$(cd "$(dirname "$0")/../Resources" && pwd)"
export PATH="/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"
for PY in /opt/homebrew/bin/python3 /usr/local/bin/python3 /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /usr/bin/python3; do
  [ -x "$PY" ] || continue
  if [ "$PY" = /usr/bin/python3 ] && ! xcode-select -p >/dev/null 2>&1; then continue; fi
  "$PY" -c 'import sys,sqlite3; sys.exit(sys.version_info < (3,9))' >/dev/null 2>&1 || continue
  exec "$PY" -B "$RES/app.py"
done
osascript -e 'display dialog "Folder Ferry needs Python 3.9 or later. Install it from python.org, then open the app again." with title "Folder Ferry" buttons {"OK"} default button 1'
'''


def main():
    dist = ROOT / "dist"
    app = dist / "light" / f"{NAME}.app"
    shutil.rmtree(app.parent, ignore_errors=True)
    res, mac = app / "Contents/Resources", app / "Contents/MacOS"
    res.mkdir(parents=True)
    mac.mkdir()
    for n in ("app.py", "engine.py", "ui.html", "icon.icns"):
        shutil.copy(ROOT / "mover" / n, res / n)
    shutil.copy(ROOT / "LICENSE", res / "LICENSE.txt")
    (mac / "FolderFerry").write_bytes(LAUNCHER.encode())
    (mac / "FolderFerry").chmod(0o755)
    with open(app / "Contents/Info.plist", "wb") as f:
        plistlib.dump({**PLIST, "CFBundleExecutable": "FolderFerry", "CFBundleIconFile": "icon"}, f)
    out = dist / "Folder_Ferry_light.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(app.rglob("*")):
            if p.is_file():
                i = zipfile.ZipInfo(str(p.relative_to(app.parent)))
                i.create_system, i.compress_type = 3, zipfile.ZIP_DEFLATED
                i.external_attr = (0o100755 if p.parent == mac else 0o100644) << 16
                z.writestr(i, p.read_bytes())
    print(out)


if __name__ == "__main__":
    main()
