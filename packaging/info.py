"""App details shared by the light build and the standalone build."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "Folder Ferry"
IDENTIFIER = "local.folderferry.app"
VERSION = re.search(r'^VERSION = "(.+)"', (ROOT / "mover/app.py").read_text("utf-8"), re.M).group(1)
WHY = NAME + " copies your cloud files to the drive you choose."
PLIST = {
    "CFBundleName": NAME, "CFBundleDisplayName": NAME, "CFBundleIdentifier": IDENTIFIER,
    "CFBundlePackageType": "APPL", "CFBundleShortVersionString": VERSION, "CFBundleVersion": VERSION,
    "LSMinimumSystemVersion": "13.0", "LSUIElement": True,
    "NSFileProviderDomainUsageDescription": WHY,
    "NSRemovableVolumesUsageDescription": NAME + " saves the copy on the external drive you choose.",
    "NSDesktopFolderUsageDescription": NAME + " saves its problem list to your Desktop.",
    "NSDocumentsFolderUsageDescription": WHY, "NSDownloadsFolderUsageDescription": WHY,
    "NSAppleEventsUsageDescription": NAME + " restarts OneDrive when you ask it to free space.",
}
