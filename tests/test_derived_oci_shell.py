"""Optionally exercise the literal workflow shell using real local Skopeo, never sudo or a registry."""
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from test_derived_oci_gate import CHECK, ROOT, image, sha

SKOPEO = os.environ.get("DUSK_TEST_SKOPEO") or shutil.which("skopeo")
TOOLS = ("bash", "jq", "sh", "python3", "timeout", "stat", "realpath", "mktemp", "sha256sum")

@unittest.skipUnless(os.name == "posix" and SKOPEO and all(shutil.which(p) for p in TOOLS),
                     "requires Linux userland and optional Skopeo; never uses a real sudo")
class LocalWorkflow(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.addCleanup(self.t.cleanup)
        self.root = pathlib.Path(self.t.name).resolve()
        shim = self.root/"bin"; shim.mkdir()
        layout = self.root/"layout"
        files, raw, iid = image()
        for k,v in files.items():
            p=layout/k; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(v)
        (self.root/"policy.json").write_text(json.dumps({"default":[{"type":"reject"}],
            "transports":{"oci":{str(layout):[{"type":"insecureAcceptAnything"}]}}}))
        head="a"*40
        (self.root/"work").mkdir(mode=0o700)
        q=shlex.quote
        (shim/"git").write_text("#!/bin/sh\nset -eu\n[ \"$#\" = 2 ] && [ \"$1\" = show ] && [ \"$2\" = " +
            q(head+":tools/cloud-bootc-compose/derived_oci.py")+" ] || exit 97\nexec cat "+q(str(CHECK))+"\n")
        (shim/"git").chmod(0o700)
        (shim/"sudo").write_text("""#!/usr/bin/python3
import json, os, subprocess, sys, shutil
from pathlib import Path
r=Path(os.environ['TEST_CLOUD_ROOT']); a=sys.argv[1:]; iid=os.environ['TEST_IID']; assert a[0]=='-n'; a=a[1:]
if a[:3] == ['/usr/bin/podman','image','inspect']:
    assert a[3:]==[iid]
    print(json.dumps([dict(Id='sha256:'+iid, Digest='sha256:'+os.environ['TEST_DIGEST'],Os='linux',Architecture='amd64')]))
elif a[:1] == ['/usr/bin/rm']:
    assert a[1:4] == ['-rf','--one-file-system','--'] and len(a)==5
    path=Path(a[4]); assert path.parent==r/'work' and path.name.startswith('oci-audit.')
    shutil.rmtree(path)
elif a[:2] == ['/usr/bin/skopeo','--tmpdir']:
    w=Path(a[2]); assert w.parent==r/'work'; a=a[3:]; expected='containers-storage:@'+iid
    if a==['inspect','--raw',expected]:
        a[-1]='oci:'+str(r/'layout')
    else:
        assert a==['copy','--preserve-digests','--format','oci',expected,'oci-archive:'+str(w/'private.tar')]
        if os.environ['TEST_MODE']=='export-error': sys.exit(1)
        a[4]='oci:'+str(r/'layout')
    argv=[os.environ['TEST_SKOPEO'],'--policy',str(r/'policy.json'),'--tmpdir',str(w),*a]
    result=subprocess.run(argv,check=False)
    if not result.returncode and a[0]=='copy' and os.environ['TEST_MODE']=='corrupt':
        with (w/'private.tar').open('r+b') as f: f.write(bytes(512))
    if not result.returncode and a[0]=='copy' and os.environ['TEST_MODE']=='replace-inode':
        other=w/'replacement'; shutil.copyfile(w/'private.tar', other); other.chmod(0o600); other.replace(w/'private.tar')
    if not result.returncode and a[0]=='copy' and os.environ['TEST_MODE']=='bad-mode':
        (w/'private.tar').chmod(0o644)
    sys.exit(result.returncode)
else: sys.exit(98)
""")
        (shim/"sudo").chmod(0o700)
        self.env={"PATH":str(shim)+":/usr/bin:/bin", "HOME":str(self.root),"TEST_CLOUD_ROOT":str(self.root),
                  "TEST_IID":iid,"TEST_DIGEST":sha(raw),"TEST_SKOPEO":os.path.realpath(SKOPEO)}
        wf=(ROOT/".github/workflows/cloud-bootc-compose.yml").read_text()
        section=wf.split("          gate=DERIVED_OCI_SOURCE\n",1)[1].split("          gate=SOURCE_OCI_OUTPUT",1)[0]
        self.body=("set -euo pipefail\numask 077\nexec 3>&1 >/dev/null 2>&1\n"+
                   "trap 'echo \"BLOCKED $gate\" >&3' ERR\n"+
                   "gate=DERIVED_OCI_SOURCE\nwork="+q(str(self.root/"work"))+"\n"+
                   "iid="+iid+"\nGITHUB_SHA="+head+"\npod=(sudo -n /usr/bin/podman)\n"+
                   "space() { [[ \"$1\" =~ ^[0-9]+$ && \"$1\" -gt 32768 && \"$TEST_MODE\" != low-space ]]; }\n"+
                   textwrap.dedent(section))
    def run_mode(self, mode, receipt, changed=False):
        e=dict(self.env,TEST_MODE=mode)
        if changed: e['TEST_DIGEST']='1'*64
        p=subprocess.run(["/bin/bash","-c",self.body],env=e,capture_output=True,timeout=30)
        self.assertEqual(p.returncode==0,receipt.startswith("PASS"))
        self.assertEqual(p.stdout.decode().strip(),receipt)
        self.assertEqual(p.stderr,b"")
        self.assertEqual(list((self.root/"work").iterdir()),[])
    def test_shell_with_real_export(self): self.run_mode("good","PASS PRIVATE_DERIVED_OCI_GRAPH")
    def test_shell_corrupt_export_private_cleanup(self): self.run_mode("corrupt","BLOCKED DERIVED_OCI_GRAPH")
    def test_shell_source_mismatch_stops(self): self.run_mode("wrong-source","BLOCKED DERIVED_OCI_BINDING",True)
    def test_shell_low_space_stops(self): self.run_mode("low-space","BLOCKED DERIVED_OCI_SPACE")
    def test_shell_preserve_error_blocks(self): self.run_mode("export-error","BLOCKED DERIVED_OCI_EXPORT")
    def test_shell_replaced_inode_blocks(self): self.run_mode("replace-inode","BLOCKED DERIVED_OCI_OWNERSHIP")
    def test_shell_permissions_widened_blocks(self): self.run_mode("bad-mode","BLOCKED DERIVED_OCI_OWNERSHIP")
