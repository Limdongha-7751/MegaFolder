from pathlib import Path
import unittest

from megafolder.safety import BASE, Problem, uid
from megafolder.workspace import Workspace

FIX = Path(__file__).parent / "fixtures"


class LocalCase(unittest.TestCase):
    def setUp(self):
        self.root = BASE / "_local" / "tests" / uid()
        self.w = Workspace(self.root)
        self.pid = self.w.create("연구 노트", "자료 사이 변경 추적")
        self.addCleanup(self.clean)

    def clean(self):
        # Only remove disposable files this case created.
        self.assertEqual(self.root.parent, BASE / "_local" / "tests")
        for name in ("workspace.sqlite3", "workspace.sqlite3-journal",
                     "workspace.sqlite3-wal", "workspace.sqlite3-shm"):
            (self.root / name).unlink(missing_ok=True)
        if (self.root / "scratch").is_dir():
            (self.root / "scratch").rmdir()
        self.root.rmdir()

    def reject(self, code, func, *a, **kw):
        with self.assertRaises(Problem) as caught:
            func(*a, **kw)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def state(self, pid=None, origin="local"):
        return self.w.snapshot(pid or self.pid, origin)

    def rev(self, pid=None):
        return self.state(pid)["project"]["rev"]

    def save(self, text, name="노트.md", pid=None, **kw):
        return self.w.save(pid or self.pid, [dict(name=name, text=text, **kw)])["added"][0]["versionId"]

    def approve(self, vid, note="자료를 대조함"):
        self.w.version(self.pid, vid, "approve", self.rev(), note)

    def load_case(self, group="B", variant="base", approve=True):
        self.pid = self.w.demo(group, variant)
        if approve:
            self.w.change(self.pid, self.state()["project"]["draft"], self.rev())
        return self.state()

    def file(self, name):
        return next(f for f in self.state()["files"] if f["name"] == name and f["current"])
