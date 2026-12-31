"""Checks the local page's server: who may talk to it, and what it accepts."""
import http.client, json, os, shutil, sys, tempfile, threading, time, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mover"))
import app


class Server(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home, True)
        c = self.home / "Library/CloudStorage"
        for p in ("OneDrive-Personal/Photos/2020", "OneDrive-Personal/Work", "OneDrive-Contoso", "Dropbox", "Box-Box",
                  "GoogleDrive-a@b.c/My Drive/Trip", "GoogleDrive-a@b.c/Shared drives/Team", "GoogleDrive-a@b.c/.Trash"):
            (c / p).mkdir(parents=True)
        (c / "OneDrive-Personal/Photos/2020/a.jpg").write_bytes(b"x")
        self.ssd = self.home / "Volumes/SSD"
        self.ssd.mkdir(parents=True)
        real = app.drives
        self.keep = (app.CLOUD, app.HOME, app.ICLOUD, app.SETTINGS, app.engine.HOME, dict(app.S), app.engine.ICLOUD)
        app.CLOUD, app.HOME, app.ICLOUD = c, self.home, self.home / "none"
        app.SETTINGS, app.engine.HOME = self.home / "settings.json", self.home
        app.drives = lambda: [self.ssd]
        self.env = os.environ.get("HOME")
        os.environ["HOME"] = str(self.home)
        self.srv = app.http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.Page)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.one = str(c / "OneDrive-Personal")

        def undo():
            self.srv.shutdown()
            self.srv.server_close()
            app.drives = real
            app.CLOUD, app.HOME, app.ICLOUD, app.SETTINGS, app.engine.HOME = self.keep[:5]
            app.engine.ICLOUD = self.keep[6]
            app.S.clear()
            app.S.update(self.keep[5])
            os.environ["HOME"] = self.env or ""
        self.addCleanup(undo)

    def call(self, path, body=None, token=app.TOKEN, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port)
        h = {"X-Token": token}
        if host:
            h["Host"] = host
        c.request("POST" if body is not None else "GET", path, None if body is None else json.dumps(body), h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, json.loads(data) if data[:1] == b"{" else data

    def wait(self):
        for _ in range(200):
            s = self.call("/api/state")[1]
            if not s["running"]:
                return s
            time.sleep(0.05)
        self.fail("still running")

    def test_only_our_page_may_talk_to_it(self):
        self.assertEqual(self.call("/api/state", token="wrong")[0], 403)
        self.assertEqual(self.call("/api/start", {"cmd": "scan"}, token="")[0], 403)
        self.assertEqual(self.call("/api/state", host="evil.example")[0], 403)
        self.assertEqual(self.call("/api/state")[0], 200)

    def test_finds_every_cloud(self):
        names = [x["name"] for x in self.call("/api/state")[1]["info"]["sources"]]
        self.assertEqual(names, ["Box", "Dropbox", "Google My Drive (a@b.c)", "Google shared drive Team (a@b.c)",
                                 "OneDrive (Contoso)", "OneDrive (Personal)"])

    def test_folder_picker_stays_inside_the_source(self):
        ask = lambda **b: self.call("/api/folders", b)[1]
        self.assertEqual(ask(source=self.one, path="")["folders"], ["Photos", "Work"])
        self.assertEqual(ask(source=self.one, path="Photos")["folders"], ["2020"])
        for bad in ("..", "../..", "/etc", "Photos/../..", "./Photos"):
            self.assertIn("error", ask(source=self.one, path=bad), bad)
        self.assertIn("error", ask(source="/etc", path=""))

    def test_refuses_bad_requests(self):
        ok = dict(cmd="scan", source=self.one, dest=str(self.ssd), target="Copy", rules={})
        for change in (dict(cmd="rm"), dict(source="/etc"), dict(dest="/tmp"), dict(dest="icloud"), dict(target="a/b"), dict(target=".x"),
                       dict(rules={"../x": True}), dict(rules={"a": 1}), dict(rules=[]), dict(rules={"": False})):
            self.assertIn("error", self.call("/api/start", {**ok, **change})[1], change)

    def test_icloud_is_offered_after_drives_but_not_from_itself(self):
        app.ICLOUD = app.engine.ICLOUD = self.home / "Library/Mobile Documents/com~apple~CloudDocs"
        app.ICLOUD.mkdir(parents=True)
        self.assertEqual([d["path"] for d in self.call("/api/state")[1]["info"]["dests"]][:2], [str(self.ssd), "icloud"])
        b = dict(cmd="scan", dest="icloud", target="Copy", rules={})
        self.assertIn("same cloud", self.call("/api/start", {**b, "source": str(app.ICLOUD)})[1]["error"])
        self.assertEqual(self.call("/api/start", {**b, "source": self.one})[1], {})
        self.assertIsNone(self.wait()["error"])

    def test_other_clouds_come_last_and_never_copy_into_themselves(self):
        dests = self.call("/api/state")[1]["info"]["dests"]
        self.assertEqual([d["kind"] for d in dests], ["drive"] + ["cloud"] * 6)
        b = dict(cmd="scan", target="Copy", rules={}, source=self.one)
        self.assertIn("same cloud", self.call("/api/start", {**b, "dest": self.one})[1]["error"])
        work = self.one.replace("Personal", "Contoso")
        self.assertEqual(self.call("/api/start", {**b, "dest": work})[1], {})
        s = self.wait()
        self.assertEqual((s["error"], s["cloud"]), (None, "OneDrive"))

    def test_scan_and_copy_chosen_folders(self):
        b = dict(source=self.one, dest=str(self.ssd), target="Copy", rules={"": False, "Photos": True})
        self.assertEqual(self.call("/api/start", {**b, "cmd": "scan"})[1], {})
        s = self.wait()
        self.assertEqual((s["error"], s["scan"]["files"]), (None, 1))
        self.assertEqual(s["info"]["rules"][self.one], b["rules"], "choices are remembered")


if __name__ == "__main__":
    unittest.main()
