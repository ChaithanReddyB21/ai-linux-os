"""Small, self-contained tests for the workflow's actual gate CLI."""
import gzip
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "tools/cloud-bootc-compose/derived_oci.py"
OCI = "application/vnd.oci.image."
def jb(x): return json.dumps(x, separators=(",", ":")).encode()
def sha(x): return hashlib.sha256(x).hexdigest()
def d(x, media): return {"mediaType": OCI + media, "size": len(x), "digest": "sha256:" + sha(x)}

def image():
    layer = io.BytesIO()
    with tarfile.open(mode="w", fileobj=layer) as tf:
        b = b"Dusk synthetic archive input only\n"; t = tarfile.TarInfo("fixture"); t.size = len(b); tf.addfile(t, io.BytesIO(b))
    wire = gzip.compress(layer.getvalue(), mtime=0)
    conf = jb({"architecture":"amd64","os":"linux","config":{},"rootfs":{"type":"layers","diff_ids":["sha256:"+sha(layer.getvalue())]}})
    man = jb({"schemaVersion":2,"mediaType":OCI+"manifest.v1+json","config":d(conf,"config.v1+json"),"layers":[d(wire,"layer.v1.tar+gzip")]})
    idx = {"schemaVersion":2,"manifests":[d(man,"manifest.v1+json")]}
    files = {"oci-layout":jb({"imageLayoutVersion":"1.0.0"}),"index.json":jb(idx)}
    files.update({"blobs/sha256/"+sha(b):b for b in (man,conf,wire)})
    return files,man,sha(conf)

def tar(path, files, mutate=lambda x:None):
    with tarfile.open(path,"w",format=tarfile.PAX_FORMAT) as out:
        for k,v in files.items():
            t=tarfile.TarInfo(k);t.size=len(v);out.addfile(t,io.BytesIO(v))
        mutate(out)

class Gate(unittest.TestCase):
    def setUp(self):
        self.td=tempfile.TemporaryDirectory(); self.addCleanup(self.td.cleanup)
        self.path=Path(self.td.name); self.files,self.raw,self.iid=image()
        self.manifest=self.path/"from-store";self.manifest.write_bytes(self.raw)
        self.arc=self.path/"private.tar"; self.expected="sha256:"+sha(self.raw)
    def run_gate(self, *, iid=None, expected=None, mutate=lambda a:None, result=True):
        tar(self.arc,self.files,mutate)
        c=subprocess.run([sys.executable,"-I","-B",str(CHECK),str(self.manifest),iid or self.iid,expected or self.expected,str(self.arc)],capture_output=True,timeout=4)
        self.assertEqual((c.returncode,c.stdout,c.stderr),(0 if result else 1,b"PASS PRIVATE_DERIVED_OCI_GRAPH\n" if result else b"BLOCKED PRIVATE_DERIVED_OCI_GRAPH\n",b""))
    def test_stream_cli(self): self.run_gate()
    def test_wrong_root(self): self.run_gate(expected="sha256:"+"1"*64,result=False)
    def test_config_for_another_iid(self): self.run_gate(iid="0"*64,result=False)
    def test_digest_changed_under_existing_name(self):
        p=next(reversed(self.files));self.files[p]=b"0"+self.files[p][1:];self.run_gate(result=False)
    def test_layer_missing(self):
        self.files.pop(next(reversed(self.files)));self.run_gate(result=False)
    def test_unused_blob(self):
        self.files["blobs/sha256/"+sha(b"extra")]=b"extra";self.run_gate(result=False)
    def test_double_index(self):
        idx=json.loads(self.files["index.json"]);idx["manifests"]*=2;self.files["index.json"]=jb(idx);self.run_gate(result=False)
    def test_index_wrong_size(self):
        idx=json.loads(self.files["index.json"]);idx["manifests"][0]["size"]+=1;self.files["index.json"]=jb(idx);self.run_gate(result=False)
    def test_nonimage_manifest(self):
        self.files["oci-layout"]=jb({"imageLayoutVersion":"1.1.0"});self.run_gate(result=False)
    def test_wrong_architecture_claim(self):
        idx=json.loads(self.files["index.json"]);idx["manifests"][0]["platform"]={"os":"linux","architecture":"arm64"};self.files["index.json"]=jb(idx);self.run_gate(result=False)
    def test_no_duplicate(self): self.run_gate(mutate=lambda a:a.addfile(tarfile.TarInfo("oci-layout")),result=False)
    def test_no_traversal(self): self.run_gate(mutate=lambda a:a.addfile(tarfile.TarInfo("../index.json")),result=False)
    def test_no_link(self):
        def add(a):
            t=tarfile.TarInfo("linked");t.type=tarfile.SYMTYPE;t.linkname="index.json";a.addfile(t)
        self.run_gate(mutate=add,result=False)
    def test_no_urls(self):
        idx=json.loads(self.files["index.json"]);idx["manifests"][0]["urls"]=["https://example.invalid/"];self.files["index.json"]=jb(idx);self.run_gate(result=False)
    def test_no_duplicate_json_keys(self):
        self.files["index.json"]=self.files["index.json"].replace(b'{"schemaVersion":2,',b'{"schemaVersion":2,"schemaVersion":2,');self.run_gate(result=False)
    def test_wrong_length(self):
        f=next(reversed(self.files));self.files[f]+=b"A";self.run_gate(result=False)
    def test_source_metadata_overflow(self):
        self.manifest.write_bytes(bytes(4*1024**2+1));self.run_gate(result=False)
    def test_preflight_sizing(self):
        c=subprocess.run([sys.executable,"-I","-B",str(CHECK),str(self.manifest),self.iid,self.expected],capture_output=True,timeout=4,check=True)
        self.assertTrue(32*1024**3 < int(c.stdout) < 33*1024**3)
    def test_workflow_sequence(self):
        wf=(ROOT/".github/workflows/cloud-bootc-compose.yml").read_text()
        marks=["iid=$(inspect_id","gate=DERIVED_OCI_SOURCE","inspect --raw","gate=DERIVED_OCI_SPACE","copy --preserve-digests","PASS PRIVATE_DERIVED_OCI_GRAPH","gate=SOURCE_OCI_OUTPUT"]
        off=-1
        for mark in marks:
            off=wf.index(mark,off+1)
        self.assertIn("containers-storage:@$iid",wf); self.assertIn("sudo -n /usr/bin/skopeo",wf)
        self.assertNotIn("upload-artifact",wf)
