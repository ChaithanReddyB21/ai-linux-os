"""Offline tests; all files and directories live inside disposable fixtures."""
import hmac
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from aios import trial, trial_receipts as journal
from aios.trial_receipts import ReceiptError, stage_receipt, verify_receipt


class TrialReceiptsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "source-private"
        self.output = self.root / "copies"
        self.store = self.root / "store"
        self.output.mkdir()
        self.store.mkdir(mode=0o700)
        (self.src / "nested").mkdir(parents=True)
        (self.src / "a").write_bytes(b"personal-body")
        (self.src / "nested/b").write_bytes(b"\x01\xff")
        (self.src / "not-selected").write_bytes(b"not for the journal")
        self.task = trial.Trial(self.src, self.output, ["a", "nested/b"])
        self.ident = self.task.task_id
        self.target = self.output / self.ident
        self.path = self.store / (self.ident + ".receipt")
        self.params = dict(store=self.store, approved_output_root=self.output, key=b"t" * 32)

    def record(self):
        self.task.apply(approved=True)
        return stage_receipt(self.task, **self.params)

    def report(self):
        return verify_receipt(self.ident, **self.params)

    def test_fresh_interpreter_verifies_without_source_or_live_task(self):
        self.assertEqual(self.record(), {"task_id": self.ident, "state": "recorded", "file_count": 2})
        self.src.rename(self.root / "unavailable")
        before = self.path.read_bytes()
        for text in (b"personal-body", b"not-selected", b"source-private", b"t" * 32):
            self.assertNotIn(text, before)
        process = subprocess.run([
            sys.executable, "-B", "-c",
            "import sys,json;from aios.trial_receipts import verify_receipt;"
            "print(json.dumps(verify_receipt(sys.argv[1], sys.argv[2],"
            "approved_output_root=sys.argv[3], key=b't'*32)))",
            self.ident, str(self.store), str(self.output)],
            cwd=Path(__file__).resolve().parents[1], check=True, capture_output=True, timeout=15)
        self.assertEqual(json.loads(process.stdout),
                         {"task_id": self.ident, "state": "verified", "file_count": 2})
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual((self.target / "a").read_bytes(), b"personal-body")

    def test_live_applied_task_only_and_no_overwrite(self):
        for obj in (self.task, self.task.preview()):
            with self.assertRaises(ReceiptError):
                stage_receipt(obj, **self.params)
        self.record()
        before = self.path.read_bytes()
        with self.assertRaises(ReceiptError):
            stage_receipt(self.task, **self.params)
        self.assertEqual(before, self.path.read_bytes())
        self.task.undo(approved=True)
        self.assertEqual(self.report()["state"], "conflict")
        self.assertFalse(self.target.exists())

    def test_partial_apply_rejected(self):
        with patch.object(self.task, "_copy", side_effect=OSError("not logged")):
            with self.assertRaises(trial.TrialError):
                self.task.apply(approved=True)
        with self.assertRaises(ReceiptError):
            stage_receipt(self.task, **self.params)
        self.assertFalse(self.path.exists())

    def test_changed_before_staging_rejected(self):
        self.task.apply(approved=True)
        (self.target / "a").write_bytes(b"changed")
        with self.assertRaises(ReceiptError):
            stage_receipt(self.task, **self.params)
        self.assertFalse(self.path.exists())

    def test_content_conflict_even_with_restored_mtime(self):
        self.record()
        path = self.target / "a"
        stamp = path.stat()
        path.write_bytes(b"x" * stamp.st_size)
        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.assertEqual(self.report()["state"], "conflict")
        self.assertEqual(path.read_bytes(), b"x" * stamp.st_size)

    def test_missing_and_same_byte_replacement(self):
        self.record()
        file = self.target / "nested/b"
        original = self.root / "old"
        file.rename(original)
        self.assertEqual(self.report()["state"], "conflict")
        file.write_bytes(original.read_bytes())
        self.assertEqual(self.report()["state"], "conflict")

    def test_unrelated_child_conflict_does_not_disclose_or_open(self):
        self.record()
        extra = self.target / "private-sibling"
        extra.write_bytes(b"personal")
        with patch.object(trial, "_read", wraps=trial._read) as read:
            report = self.report()
            self.assertEqual(report["state"], "conflict")
            self.assertNotIn(extra.name, str(report))
            self.assertNotIn(extra, [call.args[0] for call in read.call_args_list])
        self.assertEqual(extra.read_bytes(), b"personal")

    def test_replaced_directory_with_original_children(self):
        self.record()
        folder = self.target / "nested"
        old = self.root / "old"
        folder.rename(old)
        folder.mkdir()
        (old / "b").rename(folder / "b")
        self.assertEqual(self.report()["state"], "conflict")

    def test_reparse_or_symlink_not_followed(self):
        self.record()
        folder = self.target / "nested"
        old = self.root / "old"
        folder.rename(old)
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(old), str(folder))
        else:
            folder.symlink_to(old, target_is_directory=True)
        self.assertEqual(self.report()["state"], "conflict")

    def test_extra_hard_links_fail_closed(self):
        self.record()
        os.link(self.target / "a", self.root / "alias")
        self.assertEqual(self.report()["state"], "conflict")
        os.link(self.path, self.root / "copy")
        with self.assertRaises(ReceiptError):
            self.report()


    def test_authentication_task_id_and_independent_approved_scope(self):
        self.record()
        foreign = self.root / "private-foreign-root"
        foreign.mkdir()
        for override in (dict(key=None), dict(key=b""), dict(key=b"x" * 32),
                         dict(approved_output_root=foreign), dict(store=self.target)):
            with self.assertRaises(ReceiptError) as err:
                verify_receipt(self.ident, **{**self.params, **override})
            self.assertNotIn("private-foreign-root", str(err.exception))
        other = "trial-" + "0" * 24
        (self.store / (other + ".receipt")).write_bytes(self.path.read_bytes())
        for bad in ("../" + self.ident, self.ident + "/file", other, "", None):
            with self.assertRaises(ReceiptError):
                verify_receipt(bad, **self.params)
        self.output.rename(self.root / "moved")
        self.output.mkdir()
        with self.assertRaises(ReceiptError):
            self.report()

    def test_tampering_truncation_and_size_limit(self):
        self.record()
        original = self.path.read_bytes()
        for bad in (b"", b"{}", original[:-1], original + b"\n",
                    original.replace(b"nested/b", b"nested/c"), b"!" * (journal.MAX_RECEIPT + 1)):
            self.path.write_bytes(bad)
            with self.assertRaises(ReceiptError):
                self.report()

    def test_authenticated_but_malformed_payloads_do_not_access_outputs(self):
        self.record()
        body = json.loads(self.path.read_bytes().split(b"\n", 1)[1])
        with journal._scope(self.ident, self.store, self.output, self.params["key"]) as scope:
            subkey = scope[-1]
        invalid = [b"{", b"[]", b'{"files":{},"files":{},"directories":{}}',
                   journal._json({**body, "unexpected": True}),
                   journal._json({**body, "directories": {}}),
                   journal._json({**body, "files": {"a": []}})]
        for unsafe in ("../a", "/a", "C:/a", "a:b", "a\\b", "nested/../a", "NUL"):
            invalid.append(journal._json({**body, "files": {unsafe: body["files"]["a"]}}))
        for value in invalid:
            mac = hmac.new(subkey, value, "sha256").hexdigest().encode()
            self.path.write_bytes(mac + b"\n" + value)
            with patch.object(journal, "_matches") as matches:
                with self.assertRaises(ReceiptError):
                    self.report()
                matches.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "POSIX ownership and directory modes")
    def test_private_store_required(self):
        self.store.chmod(0o755)
        with self.assertRaises(ReceiptError):
            self.record()
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
