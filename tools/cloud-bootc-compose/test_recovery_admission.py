"""Exercise the first admission step using only a disposable local Git remote, never GitHub."""
from pathlib import Path
import hashlib
import json
import runpy
import sys
import subprocess
import tempfile
import unittest
from test_hosted_phase1_batch import ROOT, STEPS, WF, body

BASE = "e75454ed0dd9bfece5d85bf4799a584ed5d77bc0"
PACKAGE = "5767d42e920b2610020488c90b550b8d653c343d"
URL = "https://github.com/ChaithanReddyB21/ai-linux-os.git"


def git(*args, cwd, env, data=None):
    return subprocess.check_output(["git", *args], text=True, input=data, cwd=cwd,
                                   env=env, stderr=subprocess.PIPE, timeout=12).strip()


class ExactAdmission(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.env = {"PATH": "/usr/bin:/bin", "HOME": tmp.name, "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0",
                    "GIT_ALLOW_PROTOCOL": "file", "GIT_AUTHOR_NAME": "Fixture",
                    "GIT_AUTHOR_EMAIL": "fixture@localhost", "GIT_COMMITTER_NAME": "Fixture",
                    "GIT_COMMITTER_EMAIL": "fixture@localhost"}
        self.work = self.tmp / "run"
        self.work.mkdir()
        self.remote = self.tmp / "fixture.git"
        self.head = "a"*40

    def run_step(self, **change):
        env = dict(self.env, HOSTING="github-hosted", RUNNER_OS="Linux", RUNNER_ARCH="X64",
                   GITHUB_SHA=self.head, APPROVED_HEAD=self.head, APPROVED_PACKAGE=PACKAGE,
                   BEFORE=BASE, RUNNER_TEMP=str(self.work), DUSK_PHASE1_ADMIT="1")
        env.update(change)
        return subprocess.run(["/bin/bash", "-c", body("admission")], capture_output=True,
                              text=True, cwd=self.tmp, env=env, timeout=18)

    def test_all_nonsecret_job_guards_and_secret_admission_first(self):
        gate = WF.split("  compose:",1)[1].split("    env:",1)[0]
        for mark in ("github.event_name == 'push'", "github.ref == 'refs/heads/cloud-dusk-frame'",
                     "github.repository == 'ChaithanReddyB21/ai-linux-os'",
                     "github.repository_owner == 'ChaithanReddyB21'", "github.actor == 'ChaithanReddyB21'",
                     "github.triggering_actor == 'ChaithanReddyB21'", "github.event.repository.fork == false",
                     "github.event.repository.visibility == 'public'", "github.event.repository.private == false",
                     "github.event.before == '"+BASE+"'", "vars.DUSK_PHASE1_APPROVED_PACKAGE_SHA == '"+PACKAGE+"'",
                     "vars.DUSK_PHASE1_APPROVED_HEAD_SHA == github.sha",
                     "github.event.after == github.sha", "github.event.head_commit.id == github.sha",
                     "toJSON(github.event.created) == 'false'", "toJSON(github.event.forced) == 'false'",
                     "toJSON(github.event.deleted) == 'false'", "github.run_attempt == '1'",
                     "vars.ACTIONS_RUNNER_DEBUG", "vars.ACTIONS_STEP_DEBUG"):
            self.assertIn(mark, gate)
        self.assertEqual(next(iter(STEPS)), "admission")
        # Every unconditionally running builder command follows admission in this one job.
        self.assertNotIn("continue-on-error", WF)
        for step in ("preflight","source","payload","plan","compose_disk","integrity"):
            self.assertNotRegex(STEPS[step], r"\n        if:")
        for word in ("sudo", "podman", "apt-get", "image-builder", "qemu", "skopeo", "checkout"):
            self.assertNotRegex(body("admission"), r"(?m)^\s*(?:timeout +\d+ +)?"+word+r"\b")

    def test_exact_candidate_guest_path_set_matches_export_without_vm(self):
        # Execute only the reviewed path-map fragment, not the guest verifier.
        # Check the fixed manifest independently from the workflow's abbreviated tag.
        sys.path.insert(0, str(ROOT / "os"))
        try:
            import export_layer
            entries, _ = export_layer.app_entries()
        finally:
            sys.path.remove(str(ROOT / "os"))
        info = entries["usr/lib/ai-linux-os/BUILD-INFO.json"][0]
        self.assertEqual(hashlib.sha256(info).hexdigest(),
                         "99018a37318a5583d6bf80de6903db04f5a76d032add938d4dc28a21070c7d0d")
        hashes = json.loads(info)["sources"]
        code = runpy.run_path(str(ROOT/"tools/cloud-bootc-compose/boot.py"))["PROBE_HEAD"]
        fragment = code[code.index("paths = {"):code.index("need(set(paths)")]
        ns = {"assets": hashes}
        exec(compile(fragment, "<reviewed-path-map>", "exec"), {"__builtins__":{}}, ns)
        paths = ns["paths"]
        self.assertEqual(set(paths), set(hashes)-{"Containerfile"})
        self.assertEqual(len(paths), 37)
        self.assertTrue(all(v.startswith("/") and hashlib.sha256(entries[v[1:]][0]).hexdigest()
                            == hashes[k] for k,v in paths.items()))
        self.assertEqual(set(entries), {v[1:] for v in paths.values()}
                         | {"usr/lib/ai-linux-os/BUILD-INFO.json",
                            "usr/share/icons/hicolor/scalable/apps/ai-linux-os.svg"})
        self.assertEqual(entries["usr/share/icons/hicolor/scalable/apps/ai-linux-os.svg"],
                         entries["usr/lib/ai-linux-os/ui/mark.svg"])

    def test_metadata_rejections_no_external_command_even_starts(self):
        for changes in ({"DUSK_PHASE1_ADMIT":"0"},{"DUSK_PHASE1_ADMIT":""},{"RUNNER_DEBUG":"1"},
                        {"APPROVED_HEAD":""},{"APPROVED_HEAD":"f"*40},{"BEFORE":"b"*40},
                        {"APPROVED_PACKAGE":"2"*40},{"HOSTING":"self-hosted"},{"RUNNER_ARCH":"ARM64"}):
            with self.subTest(changes=changes):
                # Empty PATH enforces rejection before mktemp, Git, install or build.
                result = self.run_step(PATH="/no-such-executable-path", **changes)
                self.assertEqual((result.returncode,result.stdout,result.stderr),
                                 (1,"BLOCKED PHASE1_ADMISSION\n",""))
                self.assertEqual(list(self.work.iterdir()), [])

    def test_real_shallow_fetch_accepts_only_exact_single_parent_chain(self):
        git("init","-q","--bare",str(self.remote), cwd=self.tmp, env=self.env)
        git("fetch","-q","--no-tags",str(ROOT),PACKAGE, cwd=self.remote, env=self.env)
        tree = git("rev-parse",PACKAGE+"^{tree}",cwd=self.remote,env=self.env)
        self.env.update(GIT_CONFIG_COUNT="1",
                        GIT_CONFIG_KEY_0="url."+self.remote.as_uri()+".insteadOf",GIT_CONFIG_VALUE_0=URL)
        for index, (parents, valid) in enumerate(((["-p",PACKAGE],True),
                                                 (["-p",BASE],False),
                                                 (["-p",PACKAGE,"-p",BASE],False))):
            with self.subTest(parents=parents):
                self.head=git("commit-tree",tree,*parents,cwd=self.remote,env=self.env,data="fixture\n")
                git("update-ref",f"refs/heads/fixture{index}",self.head,cwd=self.remote,env=self.env)
                r=self.run_step()
                self.assertEqual((r.returncode,r.stdout,r.stderr),
                                 (0,"PASS PHASE1_OWNER_ADMISSION\n","") if valid
                                 else (1,"BLOCKED PHASE1_ADMISSION\n",""))
                self.assertEqual(list(self.work.iterdir()),[])


if __name__=="__main__":
    unittest.main()
