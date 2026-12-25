"""Offline host tests: all installed-boot proofs are required, never inferred."""
import base64
import hashlib
import unittest

import boot


NONCE = "a" * 32
PRIOR = "f2eee4c7-742d-4eba-b020-892d1f8bfc2f"
CURRENT = "511227df-bcd9-4b5a-9254-b3097d94f657"
COMMON = ("START NONADMIN UEFI FEDORA_OSTREE ENFORCING INSTALLED_EXT4 "
          "PINNED_BUILD DUSK_INTEGRITY APP_LABELS WORKBENCH_CLI").split()
END = ["DISPLAY_MANAGER_UNCONFIRMED", "STILL_ENFORCING", "DONE"]
FIRST = COMMON + ["WROTE_MARKER", "BOOT:" + PRIOR] + END
SECOND = COMMON + ["WORKBENCH_OFFLINE", "TRIAL_OFFLINE", "TODAY_OFFLINE", "RESTORED_MARKER",
                   "PRIOR:" + PRIOR, "BOOT:" + CURRENT] + END


def serial(stages, phase=2):
    return "".join(f"DUSK:{NONCE}:{phase}:{stage}\r\n" for stage in stages)


class InstalledTrialMarkers(unittest.TestCase):
    def test_first_unit_and_isolation(self):
        # Only the repinned build identity may change the first boot payload.
        first = boot.probe_unit(NONCE, 1)
        self.assertEqual(hashlib.sha256(first.encode()).hexdigest(),
                         "98b8c40942e08dc742a5c35b3169b74829fc5f52f700510945d20f97dd4906ef")
        for phase in (1, 2):
            lines = boot.probe_unit(NONCE, phase).splitlines()
            for key in ("PrivateNetwork=yes", "DynamicUser=yes", "NoNewPrivileges=yes",
                        "ProtectSystem=strict", "CapabilityBoundingSet=", "ProtectHome=yes"):
                self.assertIn(key, lines)
            data, = [s.partition("=")[2] for s in lines if s.startswith("StandardInputData=")]
            source = base64.b64decode(data, validate=True)
            compile(source, "<guest>", "exec")
            for label in (b"WORKBENCH_OFFLINE", b"TRIAL_OFFLINE", b"TODAY_OFFLINE"):
                self.assertEqual(label in source, phase == 2)

    def test_order_and_multiplicity(self):
        for phase, stages, prior, current in ((1, FIRST, "", PRIOR), (2, SECOND, PRIOR, CURRENT)):
            self.assertEqual(boot.validate_markers(serial(stages, phase), NONCE, phase, prior),
                             (current, "DISPLAY_MANAGER_UNCONFIRMED"))
            for i, name in enumerate(stages):
                before, after = stages[:i], stages[i+1:]
                edits = {"omit": before + after, "repeat": before + [name, name] + after,
                         "fail": before + ["FAIL_" + name + "_PRIVATE"] + after}
                if after:
                    edits["swap"] = before + [after[0], name] + after[1:]
                for change, altered in edits.items():
                    with self.subTest(phase=phase, at=name, change=change):
                        with self.assertRaises(boot.Failure) as caught:
                            boot.validate_markers(serial(altered, phase), NONCE, phase, prior)
                        self.assertNotIn("PRIVATE", str(caught.exception))

    def test_workbench_does_not_prove_trial(self):
        line = serial(["TRIAL_OFFLINE"])
        for fake in ("", "TRIAL_OFFLINE\n", "PASS LOCAL_TRIAL_RECEIPTS CONFLICT_PRESERVED API_OFF\n",
                     "guest: " + line, line.replace(NONCE, "b" * 32), line.replace(":2:", ":1:"),
                     line.replace("_OFFLINE", "_OFFLINE PRIVATE"), line.replace("TRIAL", "FAIL_TRIAL")):
            with self.subTest(fake=fake):
                incomplete = serial(SECOND).replace(line, fake)
                with self.assertRaisesRegex(boot.Failure, "^no verified TRIAL_OFFLINE$"):
                    boot.validate_markers(incomplete, NONCE, 2, PRIOR)
                with self.assertRaisesRegex(boot.Failure, "^no verified TRIAL_OFFLINE$"):
                    boot.expired_boot(None, incomplete, NONCE, 2, PRIOR)

    def test_trial_does_not_prove_today(self):
        line = serial(["TODAY_OFFLINE"])
        for fake in ("", "TODAY_OFFLINE\n", "PASS INSTALLED TODAY ROUTINE RESTART STALE_SKIP_REJECTED API_OFF\n",
                     "guest: " + line, line.replace(NONCE, "b" * 32), line.replace(":2:", ":1:"),
                     line.replace("_OFFLINE", "_OFFLINE PRIVATE"), line.replace("TODAY", "FAIL_TODAY")):
            with self.subTest(fake=fake):
                incomplete = serial(SECOND).replace(line, fake)
                with self.assertRaisesRegex(boot.Failure, "^no verified TODAY_OFFLINE$"):
                    boot.validate_markers(incomplete, NONCE, 2, PRIOR)
                with self.assertRaisesRegex(boot.Failure, "^no verified TODAY_OFFLINE$"):
                    boot.expired_boot(None, incomplete, NONCE, 2, PRIOR)

    def test_no_cross_boot_substitution(self):
        first = serial(FIRST, 1)
        with self.assertRaises(boot.Failure):
            boot.validate_markers(first + serial(["TRIAL_OFFLINE"], 1), NONCE, 1, "")
        second = serial(SECOND)
        for bad in (second.replace(PRIOR, CURRENT), second.replace(CURRENT, PRIOR),
                    second.replace(CURRENT, "PRIVATE"), second.replace(NONCE, "b" * 32),
                    first, second + serial(["TRIAL_OFFLINE"])):
            with self.assertRaises(boot.Failure):
                boot.validate_markers(bad, NONCE, 2, PRIOR)
        with self.assertRaisesRegex(boot.Failure, "^guest poweroff timeout after probe completion$"):
            boot.expired_boot(None, second, NONCE, 2, PRIOR)


if __name__ == "__main__":
    unittest.main()

