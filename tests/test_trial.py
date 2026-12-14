"""No external files or services: every write lives inside one temporary test tree."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from aios import trial
from aios.trial import Trial, TrialError


class TrialTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "in"
        self.out = self.root / "out"
        self.out.mkdir()
        (self.source / "nested").mkdir(parents=True)
        (self.source / "a.txt").write_bytes(b"hello")
        (self.source / "nested" / "b.bin").write_bytes(b"\x00\x1a\xff")
        (self.source / "nested" / "other").write_bytes(b"private")
        self.names = ["a.txt", "nested/b.bin"]

    def stage(self):
        return Trial(self.source, self.out, self.names)

    def link_folder(self, target, link):
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)

    def test_exact_copy_manifest_discloses_no_file_bodies(self):
        task = self.stage()
        m = task.preview()
        self.assertEqual(m["state"], "staged")
        self.assertEqual(m["operation"], "copy")
        self.assertEqual(m["total_bytes"], 8)
        self.assertEqual(m["files"], [
            {"path": name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
            for name, raw in zip(self.names, [b"hello", b"\x00\x1a\xff"])
        ])
        self.assertNotIn("private", json.dumps(m))
        self.assertEqual(list(self.out.iterdir()), [])
        target = Path(m["task_dir"])
        self.assertEqual(target, self.out / task.task_id)
        m["files"][0]["path"] = "../in/a.txt"
        m["task_dir"] = str(self.source)
        self.assertEqual(task.apply(approved=True)["created"], self.names)
        self.assertEqual((target / "a.txt").read_bytes(), b"hello")
        self.assertEqual((target / "nested/b.bin").read_bytes(), b"\x00\x1a\xff")
        self.assertFalse((target / "nested/other").exists())
        self.assertEqual(task.undo(approved=True)["removed"], self.names)
        self.assertFalse(target.exists())
        self.assertEqual((self.source / "a.txt").read_bytes(), b"hello")
        self.assertEqual((self.source / "nested/other").read_bytes(), b"private")

    def test_transitions_are_explicit_and_once_only(self):
        task = self.stage()
        with self.assertRaises(TrialError):
            task.undo(approved=True)
        for value in (False, "yes", 1, None):
            with self.assertRaises(TrialError):
                task.apply(approved=value)
        self.assertEqual(list(self.out.iterdir()), [])
        task.apply(approved=True)
        with self.assertRaises(TrialError):
            task.apply(approved=True)
        with self.assertRaises(TrialError):
            task.undo()
        task.undo(approved=True)
        with self.assertRaises(TrialError):
            task.undo(approved=True)

    def test_bad_paths_names_aliases_and_no_globs(self):
        for names in ([], "a.txt", ["a.txt", "a.txt"], ["a.txt", "A.TXT"],
                      ["a.txt", "a.txt/child"], ["nested/b.bin", "Nested/other"],
                      [""], ["."], [".."], ["../a.txt"], ["nested/../a.txt"],
                      [r"..\a.txt"], ["/a.txt"], [str(self.source / "a.txt")],
                      [r"\\server\share\a.txt"], [r"C:\a.txt"], ["a.txt:stream"],
                      ["AUX.txt"], ["a.txt."], ["a.txt "], ["a.txt\n"], ["a*.txt"],
                      ["nested"], ["nested//b.bin"], ["does-not-exist"], ["./a.txt"]):
            with self.subTest(names=names), self.assertRaises(TrialError):
                Trial(self.source, self.out, names)
        for bad in (Path("in"), self.source / ".." / "in", self.root / "absent"):
            with self.assertRaises(TrialError):
                Trial(bad, self.out, ["a.txt"])
            with self.assertRaises(TrialError):
                Trial(self.source, bad, ["a.txt"])
        self.assertEqual(list(self.out.iterdir()), [])

    def test_limits_before_writes(self):
        with patch.object(trial, "MAX_BYTES", 7), self.assertRaises(TrialError):
            self.stage()
        with patch.object(trial, "MAX_FILES", 1), self.assertRaises(TrialError):
            self.stage()
        self.assertEqual(list(self.out.iterdir()), [])

    def test_source_edit_invalidates_entire_preview(self):
        task = self.stage()
        (self.source / "nested/b.bin").write_bytes(b"new")
        with self.assertRaises(TrialError):
            task.apply(approved=True)
        self.assertEqual(task.preview()["state"], "failed")
        self.assertEqual(list(self.out.iterdir()), [])

    def test_existing_target_is_never_adopted_or_removed(self):
        task = self.stage()
        target = self.out / task.task_id
        target.mkdir()
        (target / "a.txt").write_bytes(b"existing")
        with self.assertRaises(TrialError):
            task.apply(approved=True)
        with self.assertRaises(TrialError):
            task.undo(approved=True)
        self.assertEqual((target / "a.txt").read_bytes(), b"existing")

    def test_same_name_inserted_after_directory_creation(self):
        task = self.stage()
        target = self.out / task.task_id
        original = task._copy

        def inject(entry):
            if entry.path == "nested/b.bin":
                (target / "nested").mkdir()
                (target / entry.path).write_bytes(b"changed")
            original(entry)

        with patch.object(task, "_copy", side_effect=inject), self.assertRaises(TrialError):
            task.apply(approved=True)
        self.assertEqual(task.preview()["state"], "partial")
        self.assertEqual(task.undo(approved=True)["removed"], ["a.txt"])
        self.assertEqual((target / "nested/b.bin").read_bytes(), b"changed")

    def test_file_collision_at_open_does_not_truncate(self):
        task = self.stage()
        target = self.out / task.task_id
        original = task._copy

        def inject(entry):
            (target / entry.path).write_bytes(b"mine")
            original(entry)

        with patch.object(task, "_copy", side_effect=inject), self.assertRaises(TrialError):
            task.apply(approved=True)
        self.assertEqual(task.undo(approved=True)["removed"], [])
        self.assertEqual((target / "a.txt").read_bytes(), b"mine")

    def test_task_isolation_and_preservation_of_new_files(self):
        first, second = self.stage(), self.stage()
        a = Path(first.apply(approved=True)["task_dir"])
        b = Path(second.apply(approved=True)["task_dir"])
        self.assertNotEqual(a, b)
        (a / "a.txt").write_bytes(b"HELLO")
        (a / "nested/new").write_bytes(b"mine")
        result = first.undo(approved=True)
        self.assertEqual(result["state"], "conflicts")
        self.assertEqual(result["conflicts"], ["a.txt"])
        self.assertEqual(result["removed"], ["nested/b.bin"])
        self.assertEqual((a / "a.txt").read_bytes(), b"HELLO")
        self.assertEqual((a / "nested/new").read_bytes(), b"mine")
        self.assertEqual((b / "a.txt").read_bytes(), b"hello")
        self.assertEqual((b / "nested/b.bin").read_bytes(), b"\x00\x1a\xff")

    def test_replaced_identical_bytes_and_missing_file(self):
        task = self.stage()
        target = Path(task.apply(approved=True)["task_dir"])
        (target / "a.txt").rename(target / "original")
        (target / "a.txt").write_bytes(b"hello")
        (target / "nested/b.bin").unlink()
        result = task.undo(approved=True)
        self.assertEqual(result["missing"], ["nested/b.bin"])
        self.assertEqual(result["conflicts"], ["a.txt"])
        self.assertEqual((target / "a.txt").read_bytes(), b"hello")
        self.assertEqual((target / "original").read_bytes(), b"hello")

    def test_hard_links_are_rejected_on_input_and_undo(self):
        (self.source / "hard").hardlink_to(self.source / "a.txt")
        with self.assertRaises(TrialError):
            self.stage()
        (self.source / "hard").unlink()
        task = self.stage()
        target = Path(task.apply(approved=True)["task_dir"])
        (target / "linked").hardlink_to(target / "a.txt")
        self.assertIn("a.txt", task.undo(approved=True)["conflicts"])
        self.assertTrue((target / "a.txt").exists())

    def test_symlink_or_junction_at_root_and_ancestor(self):
        link = self.root / "alias"
        self.link_folder(self.source, link)
        with self.assertRaises(TrialError):
            Trial(link, self.out, ["a.txt"])
        with self.assertRaises(TrialError):
            Trial(link / "nested", self.out, ["b.bin"])
        with self.assertRaises(TrialError):
            Trial(self.source, link, ["a.txt"])
        self.link_folder(self.source / "nested", self.source / "alias")
        with self.assertRaises(TrialError):
            Trial(self.source, self.out, ["alias/b.bin"])

    def test_changed_output_root_rejected_before_apply(self):
        task = self.stage()
        other = self.root / "other"
        self.out.rename(other)
        self.link_folder(other, self.out)
        with self.assertRaises(TrialError):
            task.apply(approved=True)
        self.assertEqual(list(other.iterdir()), [])

    def test_changed_output_directory_on_undo(self):
        task = self.stage()
        target = Path(task.apply(approved=True)["task_dir"])
        moved = self.root / "moved"
        (target / "nested").rename(moved)
        self.link_folder(moved, target / "nested")
        result = task.undo(approved=True)
        self.assertIn("nested/b.bin", result["conflicts"])
        self.assertEqual((moved / "b.bin").read_bytes(), b"\x00\x1a\xff")

    @unittest.skipUnless(os.name == "posix", "requires Unix file types")
    def test_leaf_symlink_and_fifo(self):
        (self.source / "soft").symlink_to(self.source / "a.txt")
        os.mkfifo(self.source / "pipe")
        for name in ("soft", "pipe"):
            with self.assertRaises(TrialError):
                Trial(self.source, self.out, [name])

    def test_cli_is_dry_by_default(self):
        invocation = [sys.executable, "-B", "-m", "aios.trial", str(self.source),
                      str(self.out), *self.names]
        result = subprocess.run(invocation, cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, text=True, check=True, timeout=15)
        self.assertEqual(json.loads(result.stdout)["total_bytes"], 8)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_cli_confirm_apply_and_undo(self):
        argv = ["trial", "--interactive", str(self.source), str(self.out), *self.names]
        output = io.StringIO()
        with patch.object(sys, "argv", argv), patch.object(trial.secrets, "token_hex", return_value="abc"), \
                patch("builtins.input", side_effect=["trial-abc", "UNDO"]), redirect_stdout(output):
            self.assertEqual(trial.main(), 0)
        self.assertIn('"state": "applied"', output.getvalue())
        self.assertIn('"state": "undone"', output.getvalue())
        self.assertEqual(list(self.out.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
