"""Engine tests. Cloud behaviour (online only files, freeing space) is simulated, so these run anywhere."""
import contextlib, io, os, shutil, sys, tempfile, types, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mover"))
import engine as m


class Base(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home, True)
        self.src = self.home / "Library/CloudStorage/OneDrive-Personal"
        self.src.mkdir(parents=True)
        (self.home / "Desktop").mkdir()
        self.ssd = self.home / "SSD"
        self.ssd.mkdir()
        self.old = {k: getattr(m, k) for k in ("HOME", "ICLOUD", "STAGING", "STATE", "DEST", "TARGET", "RULES",
                                               "PROG", "online_only", "free_local", "copy_one", "upload_status", "STALL")}
        self.addCleanup(lambda: [setattr(m, k, v) for k, v in self.old.items()])
        m.HOME, m.ICLOUD, m.STAGING = self.home, self.home / "iCloud", self.home / "tmp"
        m.STATE, m.DEST, m.TARGET, m.RULES = self.home / "s.db", self.ssd, "Copy", {}
        m.STOP.clear()
        self.addCleanup(setattr, m.time, "sleep", m.time.sleep)
        m.time.sleep = lambda s: None
        self.fresh()
        self.local = set()                    # files the pretend cloud app has downloaded
        m.online_only = lambda p: str(p).startswith(str(self.src)) and str(p) not in self.local
        m.free_local = lambda ps, unpin, where: self.local.difference_update(ps)
        real = m.read_through

        def fetch(p):
            if str(p).startswith(str(self.src)):
                self.local.add(str(p))
            return real(p)
        m.read_through = fetch
        self.addCleanup(setattr, m, "read_through", real)

    def fresh(self):
        m.PROG = {k: 0 for k in m.PROG}

    def write(self, rel, data=b"x", root=None):
        p = (root or self.src) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        os.utime(p, (1.5e9, 1.5e9))
        return p

    def run_(self, cmd, source=None, **k):
        a = dict(source=str(source or self.src), dest=str(self.ssd), icloud=False, batch_gb=5, reserve_gb=0,
                 limit_gb=None, unpin=False, parallel=8)
        a.update(k)
        self.fresh()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            getattr(m, "cmd_" + cmd)(types.SimpleNamespace(**a))
        return out.getvalue()

    def copied(self):
        root = self.ssd / "Copy"
        return {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}

    def status(self):
        return {os.path.relpath(p, self.src): s for p, s in m.open_db().execute("SELECT path, status FROM files")}


class Copying(Base):
    def test_copies_everything_as_is(self):
        names = {"a.txt", "Docs/.hidden", "Docs/zero", 'odd & "name" #1.pdf', "cafe\u0301.jpg"}
        for n in names:
            self.write(n, b"" if n.endswith("zero") else n.encode())
        self.write(".DS_Store")
        (self.src / "Empty/Deep").mkdir(parents=True)
        self.run_("copy")
        self.assertEqual(self.copied(), names)
        self.assertTrue((self.ssd / "Copy/Empty/Deep").is_dir())
        self.assertEqual(int(os.stat(self.ssd / "Copy/a.txt").st_mtime), 1500000000)
        self.assertEqual(self.local, set(), "downloads must be freed")
        self.assertEqual({str(p.relative_to(self.src)) for p in self.src.rglob("*") if p.is_file()},
                         names | {".DS_Store"}, "the source must not change")
        self.assertIn("5 files match", self.run_("verify"))

    def test_never_overwrites(self):
        self.write("a.txt", b"new")
        self.write("Copy/a.txt", b"old", self.ssd)
        self.run_("copy")
        self.assertEqual((self.ssd / "Copy/a.txt").read_bytes(), b"old")
        self.assertEqual(self.status(), {"a.txt": "conflict"})

    def test_resume_skips_finished_and_restores_removed(self):
        for i in range(5):
            self.write(f"{i}.txt", bytes([i]))
        self.run_("copy")
        calls, real = [], m.copy_one
        m.copy_one = lambda p, d, h: calls.append(p) or real(p, d, h)
        self.run_("copy")
        self.assertEqual(calls, [])
        (self.ssd / "Copy/3.txt").unlink()
        self.run_("copy")
        self.assertEqual([os.path.basename(c) for c in calls], ["3.txt"])

    def test_changed_source_is_not_called_done(self):
        p = self.write("a.txt", b"one")
        self.run_("copy")
        p.write_bytes(b"longer now")
        self.run_("copy")
        self.assertEqual(self.status()["a.txt"], "conflict")

    def test_failed_file_is_retried(self):
        self.write("a.txt")
        real, m.copy_one = m.copy_one, lambda *a: (_ for _ in ()).throw(OSError("network"))
        self.run_("copy")
        self.assertEqual(self.status(), {"a.txt": "failed"})
        m.copy_one = real
        self.run_("copy")
        self.assertEqual(self.status(), {"a.txt": "uploaded"})

    def test_drive_pulled_out(self):
        for i in range(6):
            self.write(f"{i}.txt")
        n, real = [0], m.copy_one

        def pull(p, d, h):
            n[0] += 1
            if n[0] == 3:
                shutil.rmtree(self.ssd)
            return real(p, d, h)
        m.copy_one = pull
        with self.assertRaises(SystemExit) as e:
            self.run_("copy")
        self.assertIn("not connected", str(e.exception))
        self.assertFalse(self.ssd.exists(), "must not recreate the drive as a folder")
        self.assertEqual(len(self.status()), 2)

    def test_stop_then_resume_frees_leftovers(self):
        for i in range(30):
            self.write(f"{i}.txt", bytes([i]))
        n, real = [0], m.copy_one

        def stop(p, d, h):
            n[0] += 1
            if n[0] == 5:
                raise KeyboardInterrupt
            return real(p, d, h)
        m.copy_one = stop
        with self.assertRaises(KeyboardInterrupt):
            self.run_("copy")
        m.STOP.clear()
        m.copy_one = real
        self.run_("copy")
        self.assertEqual(len(self.copied()), 30)
        self.assertEqual(self.local, set())

    def test_trial_limit(self):
        for i in range(10):
            self.write(f"{i}.txt", b"z" * 1000)
        self.run_("copy", limit_gb=3000 / 1e9)
        self.assertEqual(len(self.copied()), 3)

    def test_icloud_upload_is_waited_for(self):
        self.write("a.txt")
        m.ICLOUD.mkdir()
        m.DEST, m.STALL = m.ICLOUD, -1
        m.upload_status = lambda ps: "0" * len(ps)
        self.run_("copy", dest=None, icloud=True)
        self.assertEqual(self.status(), {"a.txt": "copied"})
        m.upload_status = lambda ps: "1" * len(ps)
        self.run_("copy", dest=None, icloud=True)
        self.assertEqual(self.status(), {"a.txt": "uploaded"})


class ToAnotherCloud(Base):
    def setUp(self):
        super().setUp()
        m.DEST = self.home / "Library/CloudStorage/GoogleDrive-a@b.c/My Drive"
        m.DEST.mkdir(parents=True)
        self.freed = []
        m.free_local = lambda ps, unpin, where: (self.freed.extend((where, os.path.basename(p)) for p in ps),
                                                 self.local.difference_update(ps))
        for i in range(4):
            self.write(f"{i}.txt", bytes([i]))
        self.go = lambda **k: self.run_("copy", dest=str(m.DEST), **k)

    def test_done_only_after_upload_and_then_freed(self):
        marks = iter(["0000", "1100", "01", "1"])
        m.upload_status = lambda ps: next(marks)
        self.go()
        self.assertEqual(set(self.status().values()), {"uploaded"})
        self.assertEqual(sorted(n for w, n in self.freed if w == "Google Drive"), [f"{i}.txt" for i in range(4)])
        self.assertFalse((m.DEST / ".folder_ferry").exists(), "no working folder may be uploaded")

    def test_never_freed_or_called_done_without_confirmation(self):
        m.STALL = -1
        for mark in "?0e":
            m.upload_status = lambda ps, mark=mark: mark * len(ps)
            self.go()
            self.assertEqual(set(self.status().values()), {"copied"})
        self.assertEqual([x for x in self.freed if x[0] == "Google Drive"], [])
        self.assertIn("0 files match", self.run_("verify"))

    def test_late_uploads_free_space_while_paused(self):
        m.STALL, state = -1, {"up": False, "free": 100 * m.GB}
        m.upload_status = lambda ps: ("1" if state["up"] else "0") * len(ps)
        real, m.free_bytes = m.free_bytes, lambda p: state["free"]
        self.addCleanup(setattr, m, "free_bytes", real)
        self.go(limit_gb=2 / 1e9)
        self.assertEqual(set(self.status().values()), {"copied"})
        state.update(up=False, free=0)

        def tick(s):
            if s == 60:
                state["up"] = True
        m.time.sleep = tick
        free, m.free_local = m.free_local, lambda ps, u, w: (free(ps, u, w), state.update(free=100 * m.GB) if ps and w == "Google Drive" else None)
        self.go()
        self.assertEqual(set(self.status().values()), {"uploaded"})

    def test_too_big_for_the_cloud(self):
        old, m.LARGEST = m.LARGEST, {"Google Drive": 0}
        self.addCleanup(setattr, m, "LARGEST", old)
        m.GB, keep = 1, m.GB
        self.addCleanup(setattr, m, "GB", keep)
        self.go(limit_gb=None)
        self.assertEqual(set(self.status().values()), {"too large"})


class Choosing(Base):
    def setUp(self):
        super().setUp()
        for n in ("top.txt", "Photos/p.jpg", "Photos/2020/q.jpg", "Work/w.txt", "Work/Old/o.txt", "Work/Old/Keep/k.txt",
                  "Workshop/s.txt"):
            self.write(n)

    def test_rules(self):
        for rules, want in (
            ({}, {"top.txt", "Photos/p.jpg", "Photos/2020/q.jpg", "Work/w.txt", "Work/Old/o.txt",
                  "Work/Old/Keep/k.txt", "Workshop/s.txt"}),
            ({"": False, "Photos": True}, {"Photos/p.jpg", "Photos/2020/q.jpg"}),
            ({"": False, "Photos/2020": True}, {"Photos/2020/q.jpg"}),
            ({"Work": False}, {"top.txt", "Photos/p.jpg", "Photos/2020/q.jpg", "Workshop/s.txt"}),
            ({"": False, "Work": True, "Work/Old": False, "Work/Old/Keep": True}, {"Work/w.txt", "Work/Old/Keep/k.txt"}),
        ):
            with self.subTest(rules):
                shutil.rmtree(self.ssd / "Copy", True)
                m.RULES = rules
                self.run_("copy")
                self.assertEqual(self.copied(), want)
                self.assertIn(f"{len(want)} files match", self.run_("verify"))

    def test_adding_a_folder_later_keeps_progress(self):
        m.RULES = {"": False, "Photos": True}
        self.run_("copy")
        calls, real = [], m.copy_one
        m.copy_one = lambda p, d, h: calls.append(p) or real(p, d, h)
        m.RULES = {"": False, "Photos": True, "Workshop": True}
        self.run_("copy")
        self.assertEqual([os.path.basename(c) for c in calls], ["s.txt"])


class Clouds(Base):
    def test_service_names(self):
        c = self.home / "Library/CloudStorage"
        for p, want in ((c / "OneDrive-Personal/x", "OneDrive"), (c / "GoogleDrive-a@b.c/My Drive", "Google Drive"),
                        (c / "Dropbox", "Dropbox"), (c / "Box-Box", "Box"), (c / "ProtonDrive-a@b.c", "ProtonDrive"),
                        (self.home / "My Drive", "Google Drive"), (self.home / "My Drive 2", ""),
                        (m.ICLOUD / "x", "iCloud Drive"), (Path("/Volumes/X/y"), "")):
            self.assertEqual(m.service(p), want, p)

    def test_web_documents_are_reported_not_copied(self):
        for folder, skipped in (("GoogleDrive-a@b.c/My Drive", True), ("Dropbox", True), ("OneDrive-Personal", False)):
            root = self.home / "Library/CloudStorage" / folder
            self.write("Plan.gdoc", root=root)
            self.write("real.txt", root=root)
            rows = list(m.walk(root))
            self.assertEqual(rows[0][1], ["real.txt"] if skipped else ["Plan.gdoc", "real.txt"])
            self.assertEqual(rows[0][2], [("Plan.gdoc", m.WEB_DOC)] if skipped else [])

    def test_hidden_cloud_folders_and_links(self):
        root = self.home / "Library/CloudStorage/GoogleDrive-a@b.c"
        self.write(".shortcut-targets-by-id/z/other.pdf", root=root)
        self.write("My Drive/a.txt", root=root)
        os.symlink(root / ".shortcut-targets-by-id/z", root / "My Drive/Shortcut")
        rows = {os.path.relpath(d, root): (k, s) for d, k, s in m.walk(root)}
        self.assertEqual(rows, {".": ([], []), "My Drive": (["a.txt"], [("Shortcut", m.LINK)])})

    def test_old_icloud_placeholders(self):
        self.write(".report.pdf.icloud", root=m.ICLOUD)
        self.assertEqual(list(m.walk(m.ICLOUD)), [(str(m.ICLOUD), [], [(".report.pdf.icloud", m.STUB)])])


class CommandLine(Base):
    def test_progress_survives_the_rename(self):
        args = ["scan", "--source", str(self.src), "--dest", str(self.ssd), "--target", "Copy"]
        with contextlib.redirect_stdout(io.StringIO()):
            m.main(args)
            new = m.STATE
            old = new.with_name(new.name.replace("folder_ferry", "onedrive_to_icloud"))
            old.write_bytes(b"")
            m.main(args)
        self.assertTrue(new.exists() and not old.exists())

    def test_overlap_is_refused(self):
        with self.assertRaises(SystemExit) as e:
            m.main(["scan", "--source", str(self.ssd), "--dest", str(self.ssd), "--target", "x"])
        self.assertIn("overlap", str(e.exception))

    def test_include_means_only_those(self):
        self.write("A/a.txt")
        self.write("B/b.txt")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            m.main(["scan", "--source", str(self.src), "--include", "A/"])
        self.assertIn("1 files in 1 folders", out.getvalue())
        self.assertEqual(m.RULES, {"A": True, "": False})

    def test_icloud_can_be_checked_before_choosing_a_destination(self):
        self.write("a.txt", root=m.ICLOUD)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            m.main(["scan", "--source", str(m.ICLOUD)])
        self.assertIn("1 files", out.getvalue())

    def test_outside_paths_are_refused(self):
        for bad in ("../x", "/etc"):
            with self.assertRaises(SystemExit):
                m.main(["scan", "--source", str(self.src), "--include", bad])


if __name__ == "__main__":
    unittest.main()
