# Changelog

## 2.3.0

* New, experimental: copy straight from one cloud to another, such as OneDrive to Google Drive
* Space is freed and files are called done only after macOS reports them as uploaded
* If uploads catch up while the app is paused for space, it now frees that space and carries on
* Upload errors, such as a full cloud plan, are shown

## 2.2.0

* Renamed from Cloud to SSD Mover to Folder Ferry. Progress and folder choices carry over

## 2.1.0

* iCloud Drive is available as a destination in the app again, next to external drives

## 2.0.0

* Choose which folders to copy, or copy everything. Choices are remembered
* Added Dropbox, Box, iCloud Drive, other File Provider apps and any folder you pick
* The app now copies only to external drives. Copying to iCloud Drive remains available in Terminal
* Fixed: the app did not work with Python 3.11 and earlier
* Added tests, a standalone build with Python included, and an MIT license

## 1.4

* Renamed to Cloud to SSD Mover

## 1.0 to 1.3

* OneDrive and Google Drive, external drives, parallel downloads, stop and resume
