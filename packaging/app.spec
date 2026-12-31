# Standalone app with Python built in. Run on a Mac: pyinstaller packaging/app.spec
# Set SIGN_IDENTITY to a Developer ID Application certificate to sign it for sharing.
import os, sys
sys.path.insert(0, SPECPATH)
from info import IDENTIFIER, NAME, PLIST, ROOT

a = Analysis([str(ROOT / "mover/app.py")], pathex=[str(ROOT / "mover")],
             datas=[(str(ROOT / "mover/ui.html"), ".")], hiddenimports=["engine"],
             excludes=["tkinter", "unittest", "pydoc", "test"])
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="FolderFerry", console=False, upx=False,
          codesign_identity=os.environ.get("SIGN_IDENTITY") or None,
          entitlements_file=os.path.join(SPECPATH, "entitlements.plist"))
app = BUNDLE(COLLECT(exe, a.binaries, a.datas, upx=False, name="FolderFerry"), name=NAME + ".app",
             icon=str(ROOT / "mover/icon.icns"), bundle_identifier=IDENTIFIER, info_plist=PLIST)
