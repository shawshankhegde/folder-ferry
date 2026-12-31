#!/usr/bin/env python3
"""
Copy engine for Folder Ferry. Works on its own in Terminal too.

Copies a cloud folder on a Mac to an external drive, same folders, same names,
a batch at a time, so the Mac's own disk never has to hold everything.

  python3 engine.py scan   --source PATH
  python3 engine.py copy   --source PATH --dest /Volumes/MySSD --target "My files" --limit-gb 1
  python3 engine.py copy   --source PATH --dest /Volumes/MySSD --target "My files"
  python3 engine.py verify --source PATH --dest /Volumes/MySSD --target "My files"

Choose folders with --include and --exclude, relative to the source. The rule
closest to a folder wins. "." means the source itself.

  --include Photos --include Work --exclude Work/Archive

It never deletes or changes anything at the source, never overwrites a file at
the destination, and never handles a password. Stop with Ctrl+C whenever you
like. Run the same command again to resume.
"""
import argparse, csv, errno, fcntl, hashlib, json, os, signal, shutil, sqlite3, subprocess, sys, tempfile, threading, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HOME = Path.home()
GB = 1000 ** 3
SF_DATALESS = 0x40000000          # macOS flag: file is online only
LARGEST = {"iCloud Drive": 50 * GB, "OneDrive": 250 * GB}      # biggest single file each cloud accepts
STOP = threading.Event()          # tells running downloads to give up
STALL = 30 * 60                   # seconds without upload progress before moving on
STATE = HOME / ".folder_ferry.sqlite"          # main() makes this specific to source and target
STAGING = HOME / ".folder_ferry_tmp"
ICLOUD = HOME / "Library/Mobile Documents/com~apple~CloudDocs"
DEST = ICLOUD                     # main() changes this for an external drive
TARGET = "My files"
RULES = {}                        # folder choices: {relative folder: True or False}
ONEDRIVE_BIN = "/Applications/OneDrive.app/Contents/MacOS/OneDrive"
# Documents that live on the web. On a Mac these are only links, with no content to copy.
WEB_DOCS = {".gdoc", ".gsheet", ".gslides", ".gdraw", ".gform", ".gsite", ".gmap", ".gjam", ".gscript",
            ".gtable", ".glink", ".gvid", ".paper", ".papert"}
HAS_WEB_DOCS = ("Google Drive", "Dropbox")
WEB_DOC, LINK, STUB = "web document, export it from its website", "link, not copied", "not downloaded by iCloud"
# Caches and bins the cloud apps keep inside their folders
CLOUD_HIDDEN = {".shortcut-targets-by-id", ".Trash", ".Trashes", ".Encrypted", ".tmp.driveupload",
                ".tmp.drivedownload", ".dropbox.cache", ".dropbox"}
# Finder and OneDrive housekeeping, not user files
JUNK = {".DS_Store", "Icon\r", ".849C9593-D756-4E56-8D6E-42412F2A707B"}

EVICT_SCRIPT = '''
ObjC.import("Foundation");
function run(argv) {
  const s = $.NSString.stringWithContentsOfFileEncodingError(argv[0], 4, null).js;
  s.split("\\0").filter(p => p).forEach(p =>
    $.NSFileManager.defaultManager.evictUbiquitousItemAtURLError($.NSURL.fileURLWithPath(p), null));
}
'''

UPLOADED_SCRIPT = '''
ObjC.import("Foundation");
function run(argv) {
  const s = $.NSString.stringWithContentsOfFileEncodingError(argv[0], 4, null).js;
  return s.split("\\0").filter(p => p).map(p => {
    const url = $.NSURL.fileURLWithPath(p), read = key => {
      const v = Ref();
      try { return url.getResourceValueForKeyError(v, key, null) ? v[0] : undefined; } catch (e) { return undefined; }
    };
    const yes = v => { try { return !!v.js; } catch (e) { return false; } };
    if (!yes(read("NSURLIsUbiquitousItemKey"))) return "?";
    if (yes(read("NSURLUbiquitousItemIsUploadedKey"))) return yes(read("NSURLUbiquitousItemIsUploadingKey")) ? "0" : "1";
    try { const e = read("NSURLUbiquitousItemUploadingErrorKey"); if (e && !e.isNil() && e.code) return "e"; } catch (e) {}
    return "0";
  }).join("");
}
'''


def say(msg):
    print(time.strftime("%H:%M:%S ") + msg, flush=True)


def online_only(path):
    return bool(getattr(os.stat(path), "st_flags", 0) & SF_DATALESS)


def emit(**data):
    """Structured progress for the app window. Silent when run in Terminal."""
    if os.environ.get("FOLDER_FERRY_UI"):
        print("@@" + json.dumps(data), flush=True)


PROG = dict(total_files=0, total_bytes=0, copied_files=0, copied_bytes=0, up_files=0, up_bytes=0, issues=0, webdocs=0)


def bump(kind, size):
    PROG[kind + "_files"] += 1
    PROG[kind + "_bytes"] += size


def free_bytes(path):
    path = Path(path)
    while not path.exists():
        path = path.parent
    return shutil.disk_usage(path).free


def find_source(arg):
    p = Path(arg).expanduser()
    if not p.is_dir():
        sys.exit(f"Folder not found: {p}")
    return p


def service(path):
    """Name of the cloud app a folder belongs to, or an empty string for an ordinary folder."""
    parts = Path(path).parts
    for root, name in ((HOME / "Library/CloudStorage", None), (ICLOUD, "iCloud Drive"),
                       (HOME / "My Drive", "Google Drive"), (HOME / "Dropbox", "Dropbox")):
        n = len(root.parts)
        if parts[:n] == root.parts:
            if name:
                return name
            if len(parts) > n:
                app = parts[n].partition("-")[0]
                return {"GoogleDrive": "Google Drive"}.get(app, app)
    return ""


def wanted(rel):
    """Is this folder ticked? The closest rule at or above it decides. No rules means everything."""
    while True:
        if rel in RULES:
            return RULES[rel]
        if not rel:
            return True
        rel = os.path.dirname(rel)


def worth_entering(rel):
    return wanted(rel) or any(on and (not rel or r.startswith(rel + "/")) for r, on in RULES.items())


def walk(root):
    """Yields (folder, files to copy, [(name, why it is skipped)]) for every ticked folder."""
    def oops(e):
        say(f"WARNING cannot read this folder, its files are NOT included: {e}")
        PROG["issues"] += 1
    app = service(root)
    for d, dirs, names in os.walk(root, onerror=oops):
        rel = os.path.relpath(d, root)
        rel = "" if rel == "." else rel
        links = {x for x in dirs + names if os.path.islink(os.path.join(d, x))}
        dirs[:] = sorted(x for x in dirs if x not in links and not (app and x in CLOUD_HIDDEN)
                         and worth_entering(os.path.join(rel, x)))
        if not wanted(rel):
            continue
        keep, skips = [], [(x, LINK) for x in sorted(links)]
        for x in sorted(names):
            if x in links or x in JUNK or x.startswith("._") or (app and x in CLOUD_HIDDEN):
                continue
            if app in HAS_WEB_DOCS and os.path.splitext(x)[1].lower() in WEB_DOCS:
                skips.append((x, WEB_DOC))
            elif app == "iCloud Drive" and x.startswith(".") and x.endswith(".icloud"):
                skips.append((x, STUB))         # how macOS 13 and earlier show online only files
            else:
                keep.append(x)
        yield d, keep, skips


# ---------- state ----------
def open_db():
    db = sqlite3.connect(STATE)
    db.execute("""CREATE TABLE IF NOT EXISTS files(
        path TEXT PRIMARY KEY, size INT, mtime INT, sha TEXT, status TEXT, note TEXT)""")
    db.execute("CREATE TABLE IF NOT EXISTS downloaded(path TEXT PRIMARY KEY)")   # still to be freed
    return db


def record(db, p, status, sha=None, note=""):
    st = os.stat(p)
    db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?,?)",
               (p, st.st_size, int(st.st_mtime), sha, status, note))
    db.commit()


def previous(db, p):
    """Status from an earlier run, or None if the file is new or has changed since."""
    row = db.execute("SELECT size, mtime, status FROM files WHERE path=?", (p,)).fetchone()
    if row:
        st = os.stat(p)
        if row[0] == st.st_size and row[1] == int(st.st_mtime):
            return row[2]
    return None


# ---------- moving bytes ----------
def read_through(p):
    """Reading an online only file makes its cloud app download it. Returns its SHA-256."""
    h, n, size = hashlib.sha256(), 0, os.stat(p).st_size
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(4 << 20), b""):
            if STOP.is_set():
                raise OSError("stopped")
            h.update(block)
            n += len(block)
    if n != size:
        raise OSError(f"read {n} of {size} bytes")
    return h.hexdigest()


def wait_for_space(needs, reserve, relief=None):
    """needs: [(path, bytes)]. Needs on the same disk are added together. relief may free some while waiting."""
    told = 0
    while True:
        per_disk = {}
        for path, b in needs:
            q = Path(path)
            while not q.exists():
                q = q.parent
            dev = os.stat(q).st_dev
            per_disk[dev] = (q, per_disk.get(dev, (q, 0))[1] + b)
        short = [(q, b + reserve - free_bytes(q)) for q, b in per_disk.values()
                 if free_bytes(q) < b + reserve]
        if not short:
            return
        if relief:
            relief()
        if time.time() - told > 900:
            for q, b in short:
                say(f"PAUSED: need {b / GB:.1f} GB more on the disk holding {q}. "
                    "Continues by itself once space frees up.")
            told = time.time()
        emit(phase="space", need=max(b for _, b in short),
             where="This Mac" if os.stat(short[0][0]).st_dev == os.stat(HOME).st_dev else DEST.name)
        time.sleep(60)


def free_local(paths, unpin, where):
    """Turn files this script downloaded back into online only files."""
    paths = [p for p in paths if not online_only(p)]
    if not paths:
        return
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write("\0".join(paths))
    try:
        subprocess.run(["osascript", "-l", "JavaScript", "-e", EVICT_SCRIPT, f.name], capture_output=True)
    finally:
        os.unlink(f.name)
    time.sleep(3)
    left = [p for p in paths if not online_only(p)]
    if left and unpin and where == "OneDrive":
        say(f"Freeing {len(left)} files with OneDrive's own command (OneDrive restarts)")
        subprocess.run(["osascript", "-e", 'quit app "OneDrive"'], capture_output=True)
        time.sleep(10)
        try:
            for p in left:
                subprocess.run([ONEDRIVE_BIN, "/unpin", p], capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            say("OneDrive's command did not respond, leaving the rest")
        finally:
            subprocess.run(["open", "-g", "-a", "OneDrive"], capture_output=True)
            time.sleep(20)
        left = [p for p in left if not online_only(p)]
    if left:
        size = sum(os.stat(p).st_size for p in left)
        say(f"NOTE {len(left)} files ({size / GB:.1f} GB) are still on this Mac. "
            + ("In Finder, right click the OneDrive folder and choose Free Up Space." if where == "OneDrive"
               else f"In Finder, right click them in {where} and choose Remove Download."))


def upload_status(paths):
    """One mark for each path, from macOS: 1 uploaded, 0 not yet, e upload error, ? not known to the cloud app."""
    if not paths:
        return ""
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write("\0".join(paths))
    try:
        r = subprocess.run(["osascript", "-l", "JavaScript", "-e", UPLOADED_SCRIPT, f.name],
                           capture_output=True, text=True)
    finally:
        os.unlink(f.name)
    marks = r.stdout.strip()
    if r.returncode or len(marks) != len(paths):
        say("WARNING could not read the upload status: " + (r.stderr.strip() or "unexpected answer"))
        return "?" * len(paths)
    return marks


def settle(db, pairs, wait):
    """Wait for uploads, note them, then free the local copies. pairs: {source: dest}"""
    name = service(DEST)
    pending, last, told = dict(pairs), time.time(), 0
    if pending and wait:
        time.sleep(10)                        # let the cloud app notice new files before trusting its answer
    while pending:
        marks = upload_status(list(pending.values()))
        done = [s for s, m in zip(list(pending), marks) if m == "1"]
        emit(uperrors=marks.count("e"))
        if done:
            db.executemany("UPDATE files SET status='uploaded' WHERE path=?", [(s,) for s in done])
            db.commit()
            for s in done:
                bump("up", os.stat(s).st_size)
            emit(progress=PROG)
            free_local([pending.pop(s) for s in done], False, name)
            last = time.time()
        if not pending or not wait:
            break
        silent = set(marks) == {"?"}             # nothing at all is known, so a long wait would not help
        if time.time() - last > (STALL / 10 if silent else STALL):
            say(f"{name} has not reported any finished upload for a while. Moving on, "
                f"{len(pending)} files will be checked again later."
                + (f" {marks.count('e')} have an upload error, so check that {name} has free space."
                   if "e" in marks else ""))
            break
        if time.time() - told > 300:
            say(f"Waiting for {name} to upload {len(pending):,} files")
            told = time.time()
        emit(phase="upload", waiting=len(pending))
        time.sleep(20)


def settle_all(db, src, dest_of):
    """Look again at every copy whose upload was not confirmed yet."""
    settle(db, {p: str(dest_of(p)) for (p,) in db.execute("SELECT path FROM files WHERE status='copied'").fetchall()
                if os.path.exists(p) and dest_of(p).exists()}, wait=False)


def free_downloads(db, unpin, where):
    """Free everything this app downloaded, including leftovers from a run that was stopped."""
    paths = [p for (p,) in db.execute("SELECT path FROM downloaded")]
    here = [p for p in paths if os.path.exists(p)]
    free_local(here, unpin, where)
    local = {p for p in here if not online_only(p)}
    db.executemany("DELETE FROM downloaded WHERE path=?", [(p,) for p in paths if p not in local])
    db.commit()


def copy_one(p, dest, sha):
    """Copy outside the cloud folder first, check it, then move into place. Returns the SHA-256."""
    if dest.exists():
        if dest.is_dir() or os.stat(dest).st_size != os.stat(p).st_size or read_through(dest) != sha:
            raise FileExistsError("a different item with this name is already there")
        return sha
    part = (STAGING if service(DEST) else DEST / ".folder_ferry") / "current.part"
    shutil.copyfile(p, part)
    with open(part, "rb+") as f:
        os.fsync(f.fileno())                  # make sure it is really on the disk
    if read_through(part) != sha:
        raise OSError("copy did not match the original")
    st = os.stat(p)
    born = getattr(st, "st_birthtime", st.st_mtime)
    os.utime(part, (born, born))              # on a Mac this also moves the creation date back
    os.utime(part, (st.st_atime, st.st_mtime))
    try:
        os.rename(part, dest)
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
        shutil.copyfile(part, dest)           # the cloud folder lives on another disk
        if read_through(dest) != sha:
            dest.unlink()
            raise OSError("copy did not match the original")
        os.utime(dest, (st.st_atime, st.st_mtime))
        part.unlink()
    return sha


def batches(paths, limit):
    cur, size = [], 0
    for p in paths:
        s = os.stat(p).st_size
        if cur and size + s > limit:
            yield cur, size
            cur, size = [], 0
        cur.append(p)
        size += s
    if cur:
        yield cur, size


# ---------- commands ----------
def check_dest():
    if DEST == ICLOUD:
        if not ICLOUD.is_dir():
            sys.exit("iCloud Drive is not turned on for this Mac.")
    elif not DEST.is_dir():
        sys.exit(f"The {service(DEST)} folder is not available. Open its app, then start again to resume."
                 if service(DEST) else f"{DEST.name} is not connected. Reconnect it, then start again to resume.")


def cmd_scan(a):
    src, n, size, cloud, folders, odd, web = find_source(a.source), Counter(), Counter(), 0, 0, [], 0
    limit = LARGEST.get(service(DEST), float("inf"))
    for d, names, skips in walk(src):
        folders += Path(d) != src
        web += sum(why == WEB_DOC for _, why in skips)
        odd += [f"{why}: {os.path.join(d, x)}" for x, why in skips]
        for name in names:
            p = os.path.join(d, name)
            s, ext = os.stat(p).st_size, os.path.splitext(name)[1].lower() or "(none)"
            n[ext] += 1
            size[ext] += s
            cloud += s if online_only(p) else 0
            if s > limit:
                odd.append(f"too big for {service(DEST)}, the limit is {limit // GB} GB: {p}")
    print(f"\nFrom: {src}")
    if a.dest:
        print(f"To:   {DEST / TARGET}")
    elif a.icloud:
        print(f"To:   iCloud Drive / {TARGET}")
    print()
    print(f"{sum(n.values()):,} files in {folders:,} folders, {sum(size.values()) / GB:.1f} GB")
    for e in sorted(n, key=lambda e: -size[e])[:20]:
        print(f"   {e:<12}{n[e]:>9,}{size[e] / GB:>10.1f} GB")
    if web:
        print(f"\n{web:,} web documents are only links on a Mac. Export them from their website.")
    print(f"\nOnline only today: {cloud / GB:.1f} GB")
    print(f"Free on this Mac:  {free_bytes(HOME) / GB:.1f} GB")
    for x in odd:
        print("NOTE", x)
    print()
    emit(scan=dict(files=sum(n.values()), folders=folders, bytes=sum(size.values()), cloud=cloud,
                   types=[(e, n[e], size[e]) for e in sorted(n, key=lambda e: -size[e])],
                   notes=odd[:200], more=max(0, len(odd) - 200), webdocs=web, rules=RULES, source=str(src)))


def skip_folder(d, names):
    PROG["issues"] += max(1, len(names))
    for n in names:
        bump("total", os.stat(os.path.join(d, n)).st_size)


def copy_batch(db, src, jobs, dest_of, cloud, pairs):
    """Files arrive several at a time. Writing them stays one at a time, in order."""
    for p, job in jobs:
        try:
            record(db, p, "copied" if cloud else "uploaded", copy_one(p, dest_of(p), job.result()))
            bump("copied", os.stat(p).st_size)
            if cloud:
                pairs[p] = str(dest_of(p))
            else:
                bump("up", os.stat(p).st_size)
        except FileExistsError as e:
            say(f"LEFT ALONE {p}: {e}")
            record(db, p, "conflict", note=str(e))
            PROG["issues"] += 1
        except OSError as e:
            check_dest()
            if not src.is_dir():
                sys.exit("The source folder is no longer available. Reconnect it, then start again to resume.")
            say(f"SKIPPED for now {p}: {e}")
            if os.path.exists(p):
                record(db, p, "failed", note=str(e))
            PROG["issues"] += 1
        emit(progress=PROG)


def cmd_copy(a):
    src, db = find_source(a.source), open_db()
    check_dest()
    cloud, root, largest = bool(service(DEST)), DEST / TARGET, LARGEST.get(service(DEST), float("inf"))
    STAGING.mkdir(exist_ok=True)
    lock = open(STAGING / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("Another copy is already running on this Mac.")
    if not cloud:
        (DEST / ".folder_ferry").mkdir(exist_ok=True)

    def dest_of(p):
        return root / os.path.relpath(p, src)

    todo, pending = [], {}
    for d, names, skips in walk(src):
        PROG["webdocs"] += sum(why == WEB_DOC for _, why in skips)
        try:
            dest_of(d).mkdir(parents=True, exist_ok=True)     # empty folders are kept too
        except FileExistsError:
            say(f"WARNING a file already there has the name of this folder: {d}")
            skip_folder(d, names)
            continue
        except OSError as e:
            check_dest()
            say(f"WARNING this folder cannot be created at the destination: {d}: {e}")
            skip_folder(d, names)
            continue
        for n in names:
            p = os.path.join(d, n)
            was, s = previous(db, p), os.stat(p).st_size
            bump("total", s)
            if was == "uploaded" and not dest_of(p).exists():
                was = None                    # removed from the destination since, so copy it again
            if was == "uploaded":
                bump("copied", s)
                bump("up", s)
            if was == "copied" and dest_of(p).exists():
                pending[p] = str(dest_of(p))
                bump("copied", s)
            elif was != "uploaded":
                if s > largest:
                    record(db, p, "too large", note=f"over the {largest // GB} GB file limit")
                    PROG["issues"] += 1
                else:
                    todo.append(p)
    emit(progress=PROG)
    free_downloads(db, a.unpin, service(src))
    settle(db, pending, wait=False)
    total = sum(os.stat(p).st_size for p in todo)
    say(f"{len(todo):,} files, {total / GB:.1f} GB still to copy into {TARGET}")
    done, limit = 0, a.limit_gb * GB if a.limit_gb else None
    for batch, size in batches(todo, min(a.batch_gb * GB, limit or float("inf"))):
        if limit and done and done + size > limit:
            break
        check_dest()
        fetch = size if any(map(online_only, batch)) else 0        # cloud apps download to this Mac first
        if cloud:
            wait_for_space([(HOME, fetch), (DEST, size)], a.reserve_gb * GB, lambda: settle_all(db, src, dest_of))
        else:
            wait_for_space([(HOME, fetch)], a.reserve_gb * GB)
            wait_for_space([(DEST, size)], 2 * GB)
        say(f"Copying {len(batch):,} files, {size / GB:.2f} GB")
        emit(phase="copy")
        pairs = {}
        db.executemany("INSERT OR IGNORE INTO downloaded VALUES(?)", [(p,) for p in batch if online_only(p)])
        db.commit()
        pool = ThreadPoolExecutor(max(1, a.parallel))
        try:
            jobs = [(p, pool.submit(read_through, p)) for p in batch]
            copy_batch(db, src, jobs, dest_of, cloud, pairs)
        except BaseException:
            STOP.set()
            pool.shutdown(wait=False, cancel_futures=True)
            raise
        pool.shutdown()
        free_downloads(db, a.unpin, service(src))
        settle(db, pairs, wait=True)
        done += size
        say(f"Progress {done / GB:.1f} of {total / GB:.1f} GB, "
            f"{free_bytes(HOME) / GB:.0f} GB free on this Mac")
        if limit and done >= limit:
            break
    if cloud:
        settle(db, {p: str(dest_of(p)) for (p,) in db.execute("SELECT path FROM files WHERE status='copied'").fetchall()
                    if os.path.exists(p) and dest_of(p).exists()}, wait=True)
    summary(db)


def cmd_verify(a):
    check_dest()
    src, db, root = find_source(a.source), open_db(), DEST / TARGET
    bad, good, folders = [], 0, 0
    cloud = bool(service(DEST))
    recheck = {} if not cloud else {p: str(root / os.path.relpath(p, src)) for (p,) in
               db.execute("SELECT path FROM files WHERE status='copied'")
               if os.path.exists(p) and (root / os.path.relpath(p, src)).exists()}
    settle(db, recheck, wait=False)
    for d, names, skips in walk(src):
        folders += Path(d) != src
        there = root / os.path.relpath(d, src)
        if not there.is_dir():
            bad.append((d, "folder missing"))
        bad += [(os.path.join(d, x), why) for x, why in skips]
        for n in names:
            p, q = os.path.join(d, n), there / n
            was = previous(db, p)
            if was in ("conflict", "too large", "failed"):
                bad.append((p, was))
            elif not q.exists():
                bad.append((p, "missing"))
            elif os.stat(p).st_size != os.stat(q).st_size:
                bad.append((p, "different size"))
            elif was != "uploaded":
                bad.append((p, "copied, upload not confirmed yet" if cloud else "present, not checked by this app"))
            else:
                good += 1
    print(f"\n{good:,} files match, {folders:,} folders checked")
    emit(verify=dict(good=good, folders=folders, problems=Counter(w for _, w in bad).most_common()))
    if not bad:
        print("No problems found.\n")
        return
    for why, n in Counter(w for _, w in bad).most_common():
        print(f"   {n:>8,}  {why}")
    out = HOME / "Desktop" / "folder_ferry_problems.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([("path", "problem")] + bad)
    print(f"Full list: {out}\n")


def summary(db):
    print("\nTotals so far")
    for s, n, b in db.execute("SELECT status, count(*), sum(size) FROM files GROUP BY status ORDER BY 2 DESC"):
        s = "done" if s == "uploaded" and not service(DEST) else s
        print(f"   {s:<12}{n:>9,} files{b / GB:>10.1f} GB")
    print()


def main(argv=None):
    global TARGET, STATE, DEST, RULES
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["scan", "copy", "verify"])
    ap.add_argument("--source", required=True, help="folder to copy")
    ap.add_argument("--include", action="append", default=[], metavar="FOLDER", help="copy this folder")
    ap.add_argument("--exclude", action="append", default=[], metavar="FOLDER", help="leave this folder out")
    ap.add_argument("--target", default=TARGET, help="folder to create at the destination")
    ap.add_argument("--dest", help="external drive, such as /Volumes/MySSD, the word icloud for iCloud Drive, or another cloud's folder")
    ap.add_argument("--batch-gb", type=float, default=5)
    ap.add_argument("--parallel", type=int, default=8, help="how many files to download at once")
    ap.add_argument("--reserve-gb", type=float, default=25, help="free space never to go below")
    ap.add_argument("--limit-gb", type=float, help="stop after about this much")
    ap.add_argument("--unpin", action="store_true", help="also free space with OneDrive's own command")
    a = ap.parse_args(argv)

    TARGET = a.target.strip()
    if not TARGET or TARGET.startswith(".") or "/" in TARGET or ":" in TARGET:
        sys.exit("That folder name will not work. Avoid / and : and do not start with a dot.")
    a.source = str(find_source(a.source))
    if a.command != "scan" and not a.dest:
        sys.exit("Say where to copy to with --dest")
    a.icloud = a.dest == "icloud"
    a.dest = None if a.icloud else a.dest
    for paths, on in ((a.include, True), (a.exclude, False)):
        for f in paths:
            f = os.path.normpath(f)
            if f.startswith(("/", "..")):
                sys.exit(f"Folders to include or exclude must be inside the source: {f}")
            RULES["" if f == "." else f] = on
    if a.include and "" not in RULES:
        RULES[""] = False                     # naming folders to include means only those
    if a.dest:
        DEST = Path(a.dest)
    elif not a.icloud:
        DEST = Path("/Volumes")               # only checking files, with no destination yet
    here, there = Path(a.source).resolve(), (DEST / TARGET).resolve()
    if here == there or here in there.parents or there in here.parents:
        sys.exit("The source and the destination overlap. Choose a different folder or drive.")
    key = hashlib.sha256((a.source + "\0" + (a.dest + "\0" if a.dest else "") + TARGET).encode()).hexdigest()[:10]
    STATE = HOME / f".folder_ferry_{key}.sqlite"
    old = HOME / f".onedrive_to_icloud_{key}.sqlite"      # progress from before the app was renamed
    if old.exists() and not STATE.exists():
        if Path(f"{old}-journal").exists():
            STATE = old                       # it was cut off mid write, so SQLite must repair it in place
        else:
            old.rename(STATE)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    if a.command == "copy":
        if sys.platform != "darwin":
            sys.exit("This step needs a Mac.")
        subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
    try:
        {"scan": cmd_scan, "copy": cmd_copy, "verify": cmd_verify}[a.command](a)
    except KeyboardInterrupt:
        print("\nStopped. Run the same command to resume.")


if __name__ == "__main__":
    main()
