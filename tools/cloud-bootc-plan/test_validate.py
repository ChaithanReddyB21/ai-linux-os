"""Synthetic contract checks only; no Podman, disk or network operations."""
import copy
import json
import runpy
import unittest
from pathlib import Path

V = runpy.run_path(str(Path(__file__).with_name("validate.py")))
P, STORAGE, TAG, ESP, CTX = [V[k] for k in ("P", "STORAGE", "TAG", "ESP", "CONTEXTS")]
IID = "sha256:" + "a" * 64


def fixture():
    def stage(name, **kw):
        return {"type": P+name, **kw}

    images = {"images": stage("containers-storage", origin=P+"source",
                              references={IID: {"name": TAG}})}
    disk = stage("loopback", options={"filename": "disk.raw", "partscan": True})
    targets = [("/", 4, "ext4"), ("/boot", 3, "ext4"), ("/boot/efi", 2, "fat")]
    parts = [{"start": i*4096, "size": 4096, "type": ESP if i == 2 else "data"}
             for i in range(1, 5)]
    mounts = [stage(fs, target=path, partition=n, source="disk") for path, n, fs in targets]
    build = [stage("container-deploy", inputs=images), stage("selinux", options={"file_contexts": CTX})]
    image = [stage("truncate", options={"filename": "disk.raw"}),
             stage("sfdisk", options={"label": "gpt", "partitions": parts}, devices={"device": disk})]
    for _, n, fs in reversed(targets):
        d = stage("loopback", options={"filename": "disk.raw", "start": n*4096, "size": 4096})
        image.append(stage("mkfs."+fs, devices={"device": d}))
    image.extend([stage("mkdir"), stage("mkdir")])
    for n, target in enumerate(("mount://-/", "mount://-/boot/")):
        image.append(stage("selinux", devices={"disk": disk}, mounts=mounts[:n+1],
                           inputs={"tree": stage("tree", origin=P+"pipeline", references=["name:build"])},
                           options={"target": target, "file_contexts": "input://tree/"+CTX}))
    image.append(stage("bootc.install-to-filesystem", devices={"disk": disk}, inputs=images,
                       mounts=mounts, options={"target-imgref": TAG,
                                              "kernel-args": ["rw", "console=tty0", "console=ttyS0"]}))
    qcow = stage("qemu", options={"format": {"type": "qcow2"}, "filename": "disk.qcow2"},
                 inputs={"image": stage("files", origin=P+"pipeline",
                                        references={"name:image": {"file": "disk.raw"}})})
    return json.loads(json.dumps({"version": "2", "sources": {STORAGE: {"items": {IID: {}}}},
        "pipelines": [{"name": "build", "stages": build},
                      {"name": "image", "build": "name:build", "stages": image},
                      {"name": "qcow2", "stages": [qcow]},
                      {"name": "vpc", "stages": [stage("qemu")]}]}))


class Contract(unittest.TestCase):
    def test_expected(self):
        labels = []
        V["validate"](json.dumps(fixture()), IID, labels.append)
        self.assertEqual(len(labels), 4)
        self.assertEqual(labels[-1], "QCOW2_PLAN_ONLY_NO_DISK")

    def test_rejections(self):
        good = fixture()
        changes = [
            lambda d, p, s: d.update(version="1"),
            lambda d, p, s: d["sources"].update(other={}),
            lambda d, p, s: p.append(p[0]),
            lambda d, p, s: p.append({"name": "anaconda-tree", "stages": []}),
            lambda d, p, s: s.append({"type": P+"users"}),
            lambda d, p, s: s[-1]["inputs"]["images"]["references"][IID].update(name="other"),
            lambda d, p, s: s[-1]["options"].update({"target-imgref": "other"}),
            lambda d, p, s: s[-1]["options"]["kernel-args"].append("enforcing=0"),
            lambda d, p, s: s[-1]["options"].update({"root-ssh-authorized-keys": ["key"]}),
            lambda d, p, s: s[-1]["mounts"][2].update(partition=4),
            lambda d, p, s: s[1]["options"].update(label="dos"),
            lambda d, p, s: s[1]["options"]["partitions"][1].update(type="data"),
            lambda d, p, s: s[4].update(type=P+"mkfs.xfs"),
            lambda d, p, s: s[4]["devices"]["device"]["options"].update(start=42),
            lambda d, p, s: s.pop(-2),
            lambda d, p, s: s[-3]["inputs"]["tree"].update(references=["name:other"]),
            lambda d, p, s: s[-2]["options"].update(target="mount://-/"),
            lambda d, p, s: s[-2]["options"].update(file_contexts="anything"),
            lambda d, p, s: s[-2].update(mounts=[]),
            lambda d, p, s: p[2]["stages"][0]["options"]["format"].update(type="vmdk"),
            lambda d, p, s: p[2]["stages"][0]["inputs"]["image"].update(references={}),
        ]
        for i, change in enumerate(changes):
            d = copy.deepcopy(good)
            p = d["pipelines"]
            change(d, p, p[1]["stages"])
            with self.subTest(case=i), self.assertRaises(ValueError):
                V["validate"](json.dumps(d), IID, lambda _: None)
        for data, iid in ((json.dumps(good), "sha256:"+"b"*64), ('{"a":1,"a":2}', IID),
                          (b"x"*(2**20+1), IID), ("{", IID)):
            with self.assertRaises(ValueError):
                V["validate"](data, iid, lambda _: None)


if __name__ == "__main__":
    unittest.main()
