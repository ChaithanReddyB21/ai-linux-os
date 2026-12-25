"""Move, edit and review only disposable local fixture files; no real user paths."""
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from aios.trial import Trial, TrialError


class TrialOutputReview(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source, self.dest = self.root / "input", self.root / "output"
        self.dest.mkdir()
        (self.source / "work").mkdir(parents=True)
        (self.source / "work" / "sample").write_bytes(b"selected-private-body")
        (self.source / "other").write_text("other fixture")

    def copy(self, names=("work/sample",)):
        task = Trial(self.source, self.dest, names)
        result = task.apply(approved=True)
        return task, Path(result["task_dir"])

    def test_moved_file_is_not_successful_undo(self):
        task, target = self.copy()
        moved = self.root / "renamed"
        (target / "work" / "sample").rename(moved)
        preview = task.review_outputs()
        self.assertEqual(preview["scope"], "selected_outputs_only")
        self.assertEqual(preview["files"], [{"path": "work/sample", "outcome": "missing_at_reviewed_path"}])
        self.assertNotIn("renamed", json.dumps(preview))
        self.assertRaises(TrialError, task.undo)  # review confers no grant
        result = task.undo(approved=True)
        self.assertEqual(result["removed"], [])
        self.assertEqual(result["state"], "unconfirmed")
        self.assertEqual(result["missing"], ["work/sample"])
        self.assertEqual(moved.read_bytes(), b"selected-private-body")
        self.assertEqual(task.preview()["state"], "unconfirmed")
        self.assertRaises(TrialError, task.undo, approved=True)

    def test_whole_task_moved(self):
        task, target = self.copy(("work/sample", "other"))
        moved = self.root / "moved-task"
        target.rename(moved)
        self.assertTrue(all(f["outcome"] == "missing_at_reviewed_path"
                            for f in task.review_outputs()["files"]))
        result = task.undo(approved=True)
        self.assertEqual(result["state"], "unconfirmed")
        self.assertEqual(result["missing"], ["work/sample", "other"])
        self.assertEqual(set(result["missing_dirs"]), {str(target / "work"), str(target)})
        self.assertEqual((moved / "work" / "sample").read_bytes(), b"selected-private-body")

    def test_review_is_read_only_and_undo_rechecks_after_edit(self):
        task, target = self.copy(("work/sample", "other"))
        preview = task.review_outputs()
        self.assertTrue(all(f["outcome"] == "unchanged" for f in preview["files"]))
        self.assertNotIn("selected-private-body", json.dumps(preview))
        preview["files"].clear()
        path = target / "work" / "sample"
        path.write_text("user edit")
        self.assertEqual(task.review_outputs()["files"][0]["outcome"], "unverified")
        result = task.undo(approved=True)
        self.assertEqual(result["state"], "conflicts")
        self.assertEqual(result["removed"], ["other"])
        self.assertEqual(result["conflicts"], ["work/sample"])
        self.assertEqual(path.read_text(), "user edit")

    def test_moved_intact_child_inside_replaced_task_is_never_adopted(self):
        task, target = self.copy()
        original = self.root / "former-task"
        target.rename(original)
        # Reorganize as in a file manager. The file AND immediate parent are
        # still the original objects, but their new ancestor is not our task.
        target.mkdir()
        (original / "work").rename(target / "work")
        result = task.review_outputs()
        self.assertEqual(result["files"][0]["outcome"], "unverified")
        undo = task.undo(approved=True)
        self.assertEqual(undo["state"], "conflicts")
        self.assertEqual(undo["removed"], [])
        self.assertEqual((target / "work" / "sample").read_bytes(), b"selected-private-body")
        self.assertTrue(original.is_dir())

    def test_real_interactive_cli_reports_unconfirmed_and_nonzero_for_move(self):
        root = Path(__file__).resolve().parents[1]
        args = [sys.executable, "-u", "-B", "-m", "aios.trial", str(self.source),
                str(self.dest), "other", "--interactive"]
        with subprocess.Popen(args, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as proc:
            try:
                def read_json(start=""):
                    lines = [start]
                    while True:
                        line = proc.stdout.readline()
                        self.assertTrue(line, "trial CLI ended before displaying the result")
                        lines.append(line)
                        if line == "}\n":
                            # The trusted prompt precedes the next JSON block on one line.
                            raw = "".join(lines)
                            return json.loads(raw[raw.index("{"):])
                preview = read_json()
                proc.stdin.write(preview["task_id"] + "\n")
                proc.stdin.flush()
                applied = read_json()
                self.assertEqual(applied["state"], "applied")
                self.assertEqual(read_json()["files"][0]["outcome"], "unchanged")
                moved = self.root / "manual-save"
                (Path(applied["task_dir"]) / "other").rename(moved)
                out, err = proc.communicate("UNDO\n", timeout=5)
                self.assertEqual(proc.returncode, 1, err)
                self.assertEqual(json.loads(out[out.index("{"):])["state"], "unconfirmed")
                self.assertEqual(moved.read_text(), "other fixture")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
