#!/usr/bin/env python3
"""Folder Ferry: a local page around engine.py.

The page is served to this Mac only. Nothing leaves the Mac except what the
person's own cloud apps sync."""
import http.server, json, os, pwd, re, secrets, shutil, signal, subprocess, sys, threading, time
from collections import deque
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import engine  # noqa: E402

VERSION = "2.3.0"
HOME = Path.home()
CLOUD = HOME / "Library/CloudStorage"
ICLOUD = engine.ICLOUD
VOLUMES, ismount = Path("/Volumes"), os.path.ismount
SETTINGS = HOME / "Library/Application Support/Folder Ferry/settings.json"
OLD_SETTINGS = HOME / "Library/Application Support/Cloud to SSD Mover/settings.json"      # former name
CSV = HOME / "Desktop" / "folder_ferry_problems.csv"
PORT, TOKEN, IDLE_EXIT = 47615, secrets.token_urlsafe(24), 180

lock = threading.RLock()
BLANK = dict(running=None, limit=None, phase=None, need=0, waiting=0, progress=None, scan=None, verify=None,
             error=None, stopped=False, finished=None, target=None, source=None, dest=None, rules={},
             where="This Mac", eta=None, speed=None, cloud="", uperrors=0)
S = dict(BLANK)
log, child, last_seen, began = deque(maxlen=400), None, time.time(), None


# ---------- settings: last choices, so a restart picks up the same folders ----------
def load():
    try:
        d = json.loads((SETTINGS if SETTINGS.exists() else OLD_SETTINGS).read_text("utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save(**changes):
    try:
        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        part = SETTINGS.with_suffix(".part")
        part.write_text(json.dumps({**load(), **changes}, indent=1), "utf-8")
        part.replace(SETTINGS)
    except OSError:
        pass


# ---------- what can be copied, and where to ----------
def drives():
    """Connected external drives this person can write to."""
    out = []
    try:
        for v in sorted(VOLUMES.iterdir()):
            if (not v.is_symlink() and not v.name.startswith((".", "com.apple.", "Backups of")) and ismount(v)
                    and os.stat(v).st_dev != os.stat(HOME).st_dev and os.access(v, os.W_OK)):
                out.append(v)
    except OSError:
        pass
    return out


def subfolders(p):
    try:
        return sorted((x for x in p.iterdir() if x.is_dir() and not x.is_symlink()), key=lambda x: x.name.casefold())
    except OSError:
        return []


def sources():
    first = (pwd.getpwuid(os.getuid()).pw_gecos.split(",")[0].split() or [""])[0]
    whose, out = f"{first}s" if first else "My", []

    def add(p, name, folder, kind=""):
        out.append(dict(path=str(p), name=name, folder=re.sub("[/:]", " ", folder), kind=kind))

    for p in subfolders(CLOUD):               # OneDrive, Google Drive, Dropbox, Box, Proton Drive and others
        if p.name.startswith("."):
            continue
        app, _, who = p.name.partition("-")
        if app == "GoogleDrive":
            who = who or "Google Drive"
            for q in subfolders(p):
                if q.name.startswith("."):
                    continue
                if q.name == "Shared drives":
                    for d in subfolders(q):
                        add(d, f"Google shared drive {d.name} ({who})", d.name, "google")
                else:
                    add(q, f"Google {q.name} ({who})",
                        f"{whose} Google Drive" + ("" if q.name == "My Drive" else f" {q.name}"), "google")
        else:
            extra = f" ({who})" if who and who != app else ""
            add(p, app + extra, f"{whose} {app}" + ("" if not extra or who == "Personal" else f" {who}"), app.lower())
    for p, name, kind in ((HOME / "My Drive", "Google Drive", "google"), (HOME / "Dropbox", "Dropbox", "dropbox")):
        if p.is_dir() and not p.is_symlink():
            add(p, f"{name} (kept on this Mac)", f"{whose} {name}", kind)
    if ICLOUD.is_dir():
        add(ICLOUD, "iCloud Drive", f"{whose} iCloud Drive", "icloud")
    for p in load().get("picked", []):
        if isinstance(p, str) and Path(p).is_dir() and p not in [x["path"] for x in out]:
            add(p, f"{Path(p).name} (chosen folder)", Path(p).name)
    return out


def info():
    dests = []
    for v in drives():
        try:
            dests.append(dict(path=str(v), name=v.name, kind="drive", free=shutil.disk_usage(v).free))
        except OSError:
            pass
    here = shutil.disk_usage(HOME).free
    if ICLOUD.is_dir():                       # after the drives, so a connected drive is the first choice
        dests.append(dict(path="icloud", name="iCloud Drive", kind="icloud", free=here))
    froms = sources()
    for x in froms:                           # the other clouds, last and marked experimental in the page
        if Path(x["path"]).is_relative_to(CLOUD) and os.access(x["path"], os.W_OK):
            dests.append(dict(path=x["path"], name=x["name"], kind="cloud", free=here))
    known = load()
    return dict(sources=froms, dests=dests, free=here, version=VERSION,
                last=known.get("last") or {}, rules=known.get("rules") or {})


def children(source, rel):
    """Folders directly inside one folder of a source, for the folder picker."""
    if source not in [x["path"] for x in sources()] or not clean({rel: True}):
        return None
    app = engine.service(source)
    out = []
    for p in subfolders(Path(source) / rel):
        if app and p.name in engine.CLOUD_HIDDEN:
            continue
        out.append(p.name)
    return out


def clean(rules):
    """Checked folder choices, or None if anything points outside the source."""
    if not isinstance(rules, dict) or len(rules) > 5000:
        return None
    for k, v in rules.items():
        if not isinstance(k, str) or not isinstance(v, bool) or "\0" in k:
            return None
        if k and (k.startswith("/") or os.path.normpath(k) != k or k.split("/")[0] == ".." or k == "."):
            return None
    return rules


def pick():
    """macOS's own folder chooser, for any cloud app that is not found by itself."""
    r = subprocess.run(["osascript", "-e", 'POSIX path of (choose folder with prompt "Choose a folder to copy")'],
                       capture_output=True, text=True)
    path = r.stdout.strip().rstrip("/")
    if r.returncode or not path:
        return None
    if path not in [x["path"] for x in sources()]:
        save(picked=([path] + [p for p in load().get("picked", []) if p != path])[:10])
    return path


# ---------- running the engine ----------
def command():
    """In the packaged app there is no separate Python, so the app runs itself as the engine."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--engine"]
    return [sys.executable, "-u", os.environ.get("FOLDER_FERRY_ENGINE", str(HERE / "engine.py"))]


def follow(proc, cmd):
    global child, began
    tail = ""
    for line in proc.stdout:
        line = line.rstrip("\n")
        with lock:
            if not line.startswith("@@"):
                if line.strip():
                    log.append(line)
                    tail = line
                continue
            d = json.loads(line[2:])
            S.update(d)
            if "progress" in d:
                now, up = time.time(), d["progress"]["up_bytes"]
                if began is None:
                    began = (now, up)
                gone, moved = now - began[0], up - began[1]
                if gone > 30:
                    S["speed"] = moved / gone
                if gone > 300 and moved > 0:
                    S["eta"] = (d["progress"]["total_bytes"] - up) * gone / moved
    code = proc.wait()
    with lock:
        child = None
        S.update(running=None, phase=None, finished=None if code or S["stopped"] else cmd)
        if code and not S["stopped"]:
            S["error"] = tail or "The copy stopped unexpectedly."


def start(b):
    global child, began
    cmd = b.get("cmd")
    if cmd not in ("scan", "copy", "verify"):
        return "Unknown action"
    source, target = str(b.get("source", "")), str(b.get("target", "")).strip()
    now, dest, rules = info(), str(b.get("dest", "")), clean(b.get("rules", {}))
    if source not in [x["path"] for x in now["sources"]]:
        return "Choose what to copy first"
    if dest not in [x["path"] for x in now["dests"]] and (cmd != "scan" or dest):
        return "That destination is not available. If it is a drive, check that it is connected."
    if not target or target.startswith(".") or re.search(r"[/:]", target) or len(target) > 100:
        return "That folder name will not work. Avoid / and : and do not start with a dot."
    to = ICLOUD if dest == "icloud" else Path(dest)
    if dest and (to == Path(source) or to in Path(source).parents or Path(source) in to.parents):
        return "That is the same cloud you are copying from. Choose a different place to copy to."
    if rules is None:
        return "Those folder choices will not work. Choose them again."
    if rules.get("") is False and not any(rules.values()):
        return "Tick at least one folder"
    with lock:
        if child:
            return "Something is already running"
        args = command() + [cmd, "--source=" + source, "--target=" + target]
        args += [("--include=" if on else "--exclude=") + (k or ".") for k, on in rules.items()]
        if dest:
            args.append("--dest=" + dest)
        limit = 1 if b.get("pilot") else None
        if limit:
            args.append("--limit-gb=1")
        if b.get("unpin"):
            args.append("--unpin")
        if (source, dest, target, rules) != (S["source"], S["dest"], S["target"], S["rules"]):
            S.update(progress=None, verify=None)
        if (source, rules) != (S["source"], S["rules"]):
            S["scan"] = None
        S.update(running=cmd, limit=limit, phase=None, error=None, stopped=False, finished=None,
                 source=source, dest=dest, target=target, rules=rules, speed=None, eta=None, uperrors=0,
                 cloud=engine.service(to) if dest else "")
        if cmd == "copy":
            S["verify"] = None
        save(last=dict(source=source, dest=dest, target=target), rules={**load().get("rules", {}), source: rules})
        log.clear()
        began = None
        child = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                 encoding="utf-8", errors="replace",
                                 env={**os.environ, "FOLDER_FERRY_UI": "1", "PYTHONIOENCODING": "utf-8"})
        threading.Thread(target=follow, args=(child, cmd), daemon=True).start()


def stop():
    with lock:
        if child:
            S["stopped"] = True
            child.send_signal(signal.SIGINT)


def leave():
    stop()
    p = child
    if p:
        try:
            p.wait(20)
        except subprocess.TimeoutExpired:
            p.kill()
    os._exit(0)


# ---------- the page ----------
class Page(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, body, kind="application/json", code=200):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        for k, v in (("Content-Type", kind + "; charset=utf-8"), ("Content-Length", str(len(body))),
                     ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"),
                     ("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff"),
                     ("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                      "style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'")):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def local(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def allowed(self):
        """Only the page this app opened may talk to it, not other websites."""
        ok = self.local() and secrets.compare_digest(self.headers.get("X-Token", "").encode(), TOKEN.encode())
        if not ok:
            self.reply({"error": "Not allowed"}, code=403)
        return ok

    def do_GET(self):
        global last_seen
        url = urlsplit(self.path)
        if url.path == "/" and self.local():
            return self.reply((HERE / "ui.html").read_bytes(), "text/html")
        if not self.allowed():
            return
        if url.path == "/api/state":
            last_seen = time.time()
            now = info()
            with lock:
                return self.reply({**S, "log": list(log)[-60:], "info": now})
        self.reply({"error": "Not found"}, code=404)

    def do_POST(self):
        if not self.allowed():
            return
        try:
            b = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 1 << 20)) or b"{}")
            if not isinstance(b, dict):
                raise ValueError
        except ValueError:
            return self.reply({"error": "Bad request"}, code=400)
        err = None
        if self.path == "/api/start":
            err = start(b)
        elif self.path == "/api/stop":
            stop()
        elif self.path == "/api/folders":
            kids = children(str(b.get("source", "")), str(b.get("path", "")))
            return self.reply({"error": "Folder not available"} if kids is None else {"folders": kids})
        elif self.path == "/api/pick":
            return self.reply({"path": pick()})
        elif self.path == "/api/show":
            what = CSV if b.get("what") == "csv" else (ICLOUD if S["dest"] == "icloud" else Path(S["dest"] or "/nowhere")) / (S["target"] or "")
            if what.exists():
                subprocess.run(["open", str(what)])
        elif self.path == "/api/quit":
            self.reply({})
            threading.Thread(target=leave).start()
            return
        else:
            return self.reply({"error": "Not found"}, code=404)
        self.reply({"error": err} if err else {})


def main():
    if sys.argv[1:2] == ["--engine"]:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        return engine.main(sys.argv[2:])
    http.server.ThreadingHTTPServer.allow_reuse_address = True
    try:
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Page)
    except OSError:
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    url = f"http://127.0.0.1:{srv.server_port}/#{TOKEN}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    if sys.stdout:
        print(url, flush=True)
    if sys.platform == "darwin" and not os.environ.get("FOLDER_FERRY_NO_BROWSER"):
        subprocess.run(["open", url])
    while True:                       # quit by itself once the page is closed and nothing is running
        time.sleep(5)
        if not child and time.time() - last_seen > IDLE_EXIT:
            os._exit(0)


if __name__ == "__main__":
    main()
