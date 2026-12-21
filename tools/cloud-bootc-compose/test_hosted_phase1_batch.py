"""Offline contracts for the staged hosted Phase 1 batch; never starts a VM.

Reads the literal YAML blocks and invokes only the unprivileged shell handoffs.
The compose workflow's step ordering / shell: bash + run: | are intentional.
"""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[2]
WF = (ROOT / ".github/workflows/cloud-bootc-compose.yml").read_text()
STEPS = {m.group(1): m.group(0) for m in re.finditer(
    r"^      - name: [^\n]+\n        id: (\w+)\n.*?(?=^      - name: |\Z)",
    WF, re.M | re.S)}
def body(k):
    return textwrap.dedent(STEPS[k].split("        run: |\n", 1)[1])
def shell(script, **env):
    return subprocess.run(["/bin/bash", "-c", script], text=True, capture_output=True,
                          timeout=22, env={"PATH": "/usr/bin:/bin", **env})
class HostedPhase1(unittest.TestCase):
    def test_original_requirements_and_one_job(self):
        self.assertEqual(list(STEPS), ["admission","preflight","source","payload","plan","compose_disk",
                         "integrity","phase1_launcher","installed","graphical","timer_vm","glass_vm"])
        for name, previous in (("installed","integrity"),("graphical","installed"),("timer_vm","graphical")):
            self.assertIn("if: ${{ !cancelled() && steps."+previous+".outcome == 'success' }}", STEPS[name])
            self.assertIn('$(timeout 180 sha256sum "$disk"', body(name))
        self.assertIn("steps.graphical.outcome == 'success'", STEPS["glass_vm"])
        self.assertNotIn("continue-on-error", WF)
        self.assertNotIn("upload-artifact", WF)
    def test_disarmed_and_scoped(self):
        admission = WF.split("DUSK_PHASE1_ADMIT: >-\n", 1)[1].split("    runs-on:",1)[0]
        for mark in ("github.event.before == 'cffce02e0c6ea6c151074217f58cc55bcc183505'",
                     "vars.DUSK_PHASE1_APPROVED_PACKAGE_SHA == '3536ddeacf95b6e2a635732b9e9e43960acb135c'",
                     "github.sha == vars.DUSK_PHASE1_APPROVED_HEAD_SHA",
                     "github.event.after == github.sha", "github.event.head_commit.id == github.sha",
                     "github.run_attempt == '1'", "toJSON(github.event.forced) == 'false'",
                     "toJSON(github.event.created) == 'false'", "toJSON(github.event.deleted) == 'false'",
                     "vars.ACTIONS_STEP_DEBUG", "secrets.ACTIONS_STEP_DEBUG", "vars.ACTIONS_RUNNER_DEBUG",
                     "secrets.ACTIONS_RUNNER_DEBUG"):
            self.assertIn(mark, admission)
        self.assertIn("github.actor == 'ChaithanReddyB21' && github.triggering_actor == 'ChaithanReddyB21'", WF.split("    env:",1)[0])
        self.assertIn('[[ "$DUSK_PHASE1_PACKAGE" == "$source_sha" && "$DUSK_PHASE1_HEAD" == "$GITHUB_SHA" ]]',body("source"))
        self.assertIn('$(parent_header "$GITHUB_SHA")" == "$source_sha"', body("source"))
        self.assertIn('$(parent_header "$source_sha")" == "$DUSK_PHASE1_BEFORE"', body("source"))
        self.assertNotIn("skopeo",body("preflight").split('if [[ "$DUSK_PHASE1_ADMIT"')[0])
    def test_packaged_files_match_hosted_pins(self):
        import runpy
        files, tag = runpy.run_path(str(ROOT / "os/build.py"))["sources"]()
        manifest = hashlib.sha256(files["payload/BUILD-INFO.json"]).hexdigest()
        self.assertEqual(tag, "localhost/ai-linux-os:dev-" + manifest[:16])
        for step in ("source", "payload", "plan", "compose_disk"):
            self.assertIn("tag=" + tag, body(step))
        base, = re.findall(r"^FROM (.+)$", files["Containerfile"].decode(), re.M)
        self.assertIn("base=" + base, body("source"))
        self.assertIn("base=" + base, body("payload"))
        boot = (ROOT / "tools/cloud-bootc-compose/boot.py").read_text()
        timer = (ROOT / "tools/cloud-bootc-compose/timer_overlay.py").read_text()
        self.assertIn(manifest, boot)
        self.assertIn(manifest, timer)
        self.assertIn(hashlib.sha256(files["payload/aios/routines.py"]).hexdigest(), timer)
        for name, dest in (("ai-linux-os-add-today.desktop", "/usr/share/applications"),
                           ("ai-linux-os-add-today.py", "/usr/libexec")):
            self.assertIn('"desktop/plasma/' + name + '": "' + dest + '/' + name + '"', boot)
        for digest, name in re.findall(r"([a-f0-9]{64})  \.\./([A-Za-z0-9._]+)", body("source")):
            folder = "cloud-bootc-plan" if name == "validate.py" else "cloud-bootc-compose"
            self.assertEqual(hashlib.sha256((ROOT / "tools" / folder / name).read_bytes()).hexdigest(),
                             digest, name)
        self.assertGreaterEqual(len(re.findall(r"[a-f0-9]{64}  \.\./", body("source"))), 16)
    def test_syntax(self):
        for name in STEPS:
            with self.subTest(name=name):
                result = subprocess.run(["/bin/bash","-n"],input=body(name),text=True,capture_output=True,timeout=3)
                self.assertEqual(result.returncode,0,result.stderr)
    def test_unarmed_default_handoff(self):
        section=body("payload").split('if [[ "$DUSK_PHASE1_ADMIT" == 0 ]]; then',1)
        b='if [[ "$DUSK_PHASE1_ADMIT" == 0 ]]; then'+section[1].split("gate=PHASE1_OWNER_HANDOFF",1)[0]
        with tempfile.TemporaryDirectory() as td:
            output=Path(td)/"out"
            r=shell("set -eu\nexec 3>&1\n"+b+"\nexit 9",DUSK_PHASE1_ADMIT="0",GITHUB_OUTPUT=str(output),iid="a"*64)
            self.assertEqual((r.returncode,r.stdout,r.stderr),(0,"PASS SOURCE_OCI_INSPECT\nPASS SOURCE_OCI_AND_LINT\n",""))
            self.assertEqual(output.read_text(),"image="+"a"*64+"\n")
        self.assertLess(body("payload").index("PASS PRIVATE_DERIVED_OCI_GRAPH"),body("payload").index("archived_image=%s"))
    def test_immutable_handoffs(self):
        self.assertIn("DUSK_ARCHIVED_IMAGE: ${{ steps.payload.outputs.archived_image }}",STEPS["phase1_launcher"])
        for name in ("plan","compose_disk","integrity","phase1_launcher"):
            self.assertIn("DUSK_IMAGE: ${{ steps.payload.outputs.image }}",STEPS[name])
        self.assertIn('"$manifest" "sha256:$iid"',body("integrity"))
        self.assertIn("DUSK_DISK: ${{ steps.integrity.outputs.disk }}",STEPS["phase1_launcher"])
        runner=ROOT/"tools/cloud-bootc-compose/run_private_launcher_gate.sh"
        self.assertIn(hashlib.sha256(runner.read_bytes()).hexdigest(),body("phase1_launcher"))
        self.assertIn('--test-only "$work" "$DUSK_DISK" >&3 3>&-',body("phase1_launcher"))
    def test_stage_or_identity_mismatch_never_dispatches(self):
        default=dict(HOSTING="github-hosted",RUNNER_OS="Linux",RUNNER_ARCH="X64",DUSK_PHASE1_ADMIT="1",
                     RUNNER_TEMP="/no-such-dusk-private-stage",DUSK_STAGE="dusk.12345678",GITHUB_SHA="a"*40,
                     DUSK_PAYLOAD="b"*40,DUSK_IMAGE="c"*64,DUSK_ARCHIVED_IMAGE="c"*64,DUSK_DISK="d"*64)
        for changes in ({},{"DUSK_ARCHIVED_IMAGE":"e"*64},{"DUSK_ARCHIVED_IMAGE":""},
                        {"DUSK_DISK":"invalid"},{"DUSK_STAGE":"../invalid"},{"DUSK_PAYLOAD":""},
                        {"DUSK_PHASE1_ADMIT":"0"},{"RUNNER_DEBUG":"1"}):
            with self.subTest(changes=changes):
                r=shell(body("phase1_launcher"),**(default|changes))
                self.assertNotEqual(r.returncode,0)
                self.assertEqual(r.stdout,"BLOCKED HOSTED_LAUNCHER_BINDING\n")
                self.assertEqual(r.stderr,"")
if __name__=="__main__":
    unittest.main()
