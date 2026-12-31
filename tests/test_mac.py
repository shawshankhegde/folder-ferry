"""Runs only on a Mac: checks the parts that talk to macOS itself. No cloud account needed."""
import os, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mover"))
import engine as m


@unittest.skipUnless(sys.platform == "darwin", "needs a Mac")
class Mac(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.file = self.dir / 'odd "name" é.txt'
        self.file.write_text("x")

    def script(self, text):
        lst = self.dir / "list.txt"
        lst.write_text("\0".join([str(self.file), str(self.dir / "missing")]), "utf-8")
        return subprocess.run(["osascript", "-l", "JavaScript", "-e", text, str(lst)], capture_output=True, text=True)

    def test_freeing_script_runs_and_leaves_ordinary_files_alone(self):
        r = self.script(m.EVICT_SCRIPT)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.file.read_text(), "x")

    def test_upload_status_script_runs(self):
        r = self.script(m.UPLOADED_SCRIPT)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "??"), r.stderr)

    def test_ordinary_file_is_not_online_only(self):
        self.assertFalse(m.online_only(self.file))

    def test_copy_keeps_dates(self):
        old, m.DEST = m.DEST, self.dir / "ssd"
        self.addCleanup(setattr, m, "DEST", old)
        (m.DEST / ".folder_ferry").mkdir(parents=True)
        os.utime(self.file, (1.5e9, 1.5e9))
        m.copy_one(str(self.file), m.DEST / "out.txt", m.read_through(self.file))
        st = os.stat(m.DEST / "out.txt")
        self.assertEqual((int(st.st_mtime), int(st.st_birthtime)), (1500000000, 1500000000))


if __name__ == "__main__":
    unittest.main()
