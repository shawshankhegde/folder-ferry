# Folder Ferry

A free Mac app that copies your files from the cloud to an external drive, or on to iCloud Drive, folder for folder, without filling up your Mac. **It runs entirely on your Mac, with no middleman.**

## Why I built this

As the year was closing, I looked at where my data actually lives. Over 650 GB in Microsoft OneDrive. Another 90 GB in Google Drive. And I already pay for the 2 TB iCloud tier. Three clouds, and no single place that had everything.

I live in the Apple ecosystem, so iCloud was the obvious home for all of it. I also had a 2 TB SSD lying around in my desk, doing nothing. I wanted everything together in one place, on a drive I own.

The plan was simple. Getting there wasn't. My Mac has a 512 GB disk, and you cannot download 740 GB to that. So I built Folder Ferry.

## The problem it solves

Your files end up spread across several clouds: some in OneDrive, some in Google Drive, some in Dropbox. At some point you want one full copy of everything, so you can stop paying for storage you no longer need.

That sounds simple, but there is no easy, built in way to do it. The usual route is manual:

1. Download one folder at a time, or everything at once, to your computer.
2. Copy it to an SSD, or upload it to the new cloud.
3. Delete the local files to make room, then start again with the next folder and the next cloud.

It is slow, it is easy to lose track of what has been copied, and **your computer's own storage sets the limit**. You cannot download 600 GB to a laptop with 200 GB free.

## Why not use an online transfer service?

Online services can move files from one cloud to another, but you have to give them access to your accounts, and your files pass through their servers. Photos, tax papers, IDs: you are trusting a company you may know little about with all of it, and you cannot see for yourself how it is handled.

Folder Ferry takes that question away:

* **No middleman.** Files go from your cloud to your Mac to the place you choose. No other company is involved.
* **No new access to grant.** It uses the cloud apps you have already installed and signed in to. It never sees your passwords.
* **No account, no tracking, no server.** There is nothing to sign up for and nowhere for your data to go.
* **Open source.** You do not have to take our word for it. Anyone can read the code.

## How it works

Folder Ferry makes the trip in small loads. It downloads about 5 GB, copies it to the destination, checks every copy, frees the space on your Mac, then goes back for more. Your Mac only needs room for the current load, however much you have in the cloud.

Repeat it for each cloud, and everything ends up in one place.

### What happens to files that are only online

Most files in OneDrive and similar apps are not really on your Mac. You see the name in Finder with a cloud icon, but the contents are still online. You do not have to download anything or mark files as **Always Keep on This Device** first. Folder Ferry handles it for each batch:

1. **Spot them.** macOS marks files that are online only, so the app knows which ones need downloading.
2. **Bring them down.** The app opens each file and reads it from start to end. That makes macOS ask OneDrive, or whichever cloud app it belongs to, to download the real contents. It does this for 8 files at a time.
3. **Copy and check.** Once a file is fully on your Mac, it is copied to the destination. The copy is read back and compared with the original.
4. **Send them back.** The files it downloaded are set to online only again, which frees the space for the next batch. They stay safe in your cloud.

Files that were already stored on your Mac are copied too, but the app leaves them on your Mac afterwards.

![The app with a few folders chosen](docs/screenshot.png)

**Status: beta.** The copy logic is covered by automated tests, but few people have used the app with real accounts so far. Try the 1 GB trial first, and do not delete anything from your cloud until you have compared both sides and opened some files yourself.

## What it does

* Copies to an external drive or iCloud Drive, which is what it was built for
* Can also copy straight from one cloud to another, such as OneDrive to Google Drive (experimental)
* Copies everything, or only the folders you tick
* Downloads 8 files at a time
* Stops and resumes without starting over
* Checks each copy against the original, then can compare both sides at the end
* Never deletes or changes your originals, and never overwrites a file at the destination
* Never asks for a password. It works through the cloud apps you already use

## Which clouds you can copy from

| Cloud | How it is found | Good to know |
|---|---|---|
| OneDrive, personal and work | By itself | If space is not freed, tick the option to use OneDrive's own command |
| Google Drive, including shared drives | By itself | Choose Stream files in Google Drive. Google Docs, Sheets and Slides are only links, so export those with Google Takeout |
| Dropbox | By itself | Dropbox Paper documents are only links, so export those from Dropbox |
| Box | By itself | |
| iCloud Drive | By itself | Needs macOS 14 or later for online only files |
| Others that appear in Finder under Locations, such as Proton Drive | By itself, if the app uses Apple's File Provider | Not tested yet |
| Anything else with a folder on your Mac | Choose its folder | Space is only freed if the app supports online only files |

You need the cloud's own Mac app installed and signed in.

## Where you can copy to

| Destination | Status |
|---|---|
| External SSD or hard drive | Main use |
| iCloud Drive | Main use |
| OneDrive, Google Drive, Dropbox, Box and similar | Experimental |

For the experimental ones, install and sign in to both cloud apps. Folder Ferry copies each batch into the new cloud's folder, waits until macOS reports it as uploaded, and only then frees the space on your Mac. If an upload cannot be confirmed, the file stays on your Mac and is listed as not confirmed. Make sure the new plan has enough space, and check the files on its website before you cancel the old one.

## Install

You need macOS 13 or later, plus an external drive or enough free space in your iCloud plan. APFS is the best format for a drive used only with Macs. exFAT also works with Windows, but does not allow some characters in file names.

1. Download the zip for your Mac from the [Releases page](../../releases): `apple_silicon` or `intel`.
2. Unzip it and move the app to Applications.
3. Open it and allow access to your files when macOS asks.

If a release is not signed, macOS will refuse to open it at first. Apple explains the risk and the steps in [Open a Mac app from an unknown developer](https://support.apple.com/guide/mac-help/mh40616/mac). Only do this for a copy you got from this project's Releases page. You can also [build it yourself](#build-it-yourself).

## Use

1. Choose what to copy from and where to copy to.
2. Pick **Everything**, or tick the folders you want.
3. Click **Check my files** to see the size and whether it fits.
4. Click **Try 1 GB first**, look at the result, then copy the rest.
5. Click **Compare both sides** when it is done.

When copying to a cloud, the app also waits for each batch to upload before it frees the space. Pictures go to iCloud Drive as ordinary files and do not appear in the Photos app. Files over the cloud's own size limit are skipped and listed, such as 50 GB for iCloud Drive.

Keep the Mac open, plugged in and online. The app keeps it awake while copying.

## Not copied

* Web documents that are only links, listed in the app
* Links and shortcuts to other folders
* Finder leftovers such as `.DS_Store`
* Folder dates, Finder tags and other extra file attributes. File contents, names and modified dates are kept

## Before you cancel a cloud plan

1. Run **Compare both sides** and resolve everything it lists.
2. Export web documents, such as Google Docs, from their website. They are not in the copy.
3. Check for files other people shared with you. They may not be in your own folders.
4. Open a few files from the copy, including some large ones.
5. Keep a second copy somewhere else. A single SSD can fail or get lost.

## Privacy

The app shows its page in your browser, served from your own Mac to your own Mac only. It has no account, no tracking and no server. It keeps your folder choices and a list of finished files on your Mac:

* `~/Library/Application Support/Folder Ferry/settings.json`
* `~/.folder_ferry_*.sqlite` and `~/.folder_ferry_tmp`
* a small `.folder_ferry` folder on the external drive

Delete them whenever nothing is being copied. The app then forgets its progress, but your copied files stay, and a new run recognises identical files.

## Build it yourself

Light app, uses the Python 3.9 or later already on your Mac:

```
python3 scripts/build_light.py
```

Standalone app with Python built in:

```
pip install pyinstaller
pyinstaller packaging/app.spec
```

Or skip the app and use Terminal:

```
python3 mover/engine.py --help
```

## Help out

Reports from real accounts are the most useful thing right now, especially which cloud, which macOS version and whether space was freed. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE). This project is independent. It is not made or endorsed by Apple, Microsoft, Google, Dropbox, Box or Proton, whose names belong to them.
