"""Strict, read-only checks for one pinned bootc manifest. Never run osbuild."""
import json
import re
import sys
from pathlib import Path

P = "org.osbuild."
STORAGE = P + "containers-storage"
CONTEXTS = "etc/selinux/targeted/contexts/files/file_contexts"
TAG = "localhost/ai-linux-os:dev-4c3cd7c725a79ce8"
ESP = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"


def need(ok):
    if not ok:
        raise ValueError("plan rejected")


def unique(items):
    out = dict(items)
    need(len(items) == len(out))
    return out


def validate(data, iid, passed):
    need(len(data) <= 2**20 and re.fullmatch(r"sha256:[0-9a-f]{64}", iid))
    doc = json.loads(data, object_pairs_hook=unique)
    need(doc["version"] == "2")
    need(doc["sources"] == {STORAGE: {"items": {iid: {}}}})
    pipes = unique([(p["name"], p) for p in doc["pipelines"]])
    # The upstream disk generator also serializes unselected sibling exports.
    need({"build", "image", "qcow2"} <= pipes.keys() <=
         {"build", "image", "qcow2", "vmdk", "vpc", "ovf", "archive", "gce"})
    need(pipes["image"]["build"] == "name:build")
    build = pipes["build"]["stages"]
    need([s["type"] for s in build] == [P+"container-deploy", P+"selinux"])
    need(build[1]["options"]["file_contexts"] == CONTEXTS)
    stages = pipes["image"]["stages"]
    kinds = [s["type"] for s in stages]
    install, = [s for s in stages if s["type"] == P+"bootc.install-to-filesystem"]
    pos = stages.index(install)
    for stage in (build[0], install):
        need(stage["inputs"] == {"images": {"type": STORAGE, "origin": P+"source",
                                            "references": {iid: {"name": TAG}}}})
    opts = install["options"]
    need(opts["target-imgref"] == TAG)
    need(set(opts) <= {"target-imgref", "bootloader", "kernel-args"})
    need(opts.get("kernel-args") == ["rw", "console=tty0", "console=ttyS0"])
    need(opts.get("bootloader") in (None, "grub2", "grub", "bootupd"))
    need(not any(s["type"] in (P+"users", P+"groups", P+"ssh_authorized_keys")
                 for p in pipes.values() for s in p["stages"]))
    passed("LOCAL_SOURCE_AND_DEFAULT_ARGUMENTS")

    need(kinds[:2] == [P+"truncate", P+"sfdisk"])
    raw = stages[0]["options"]["filename"]
    need(raw == "disk.raw")
    disk = stages[1]
    need(disk["options"]["label"] == "gpt")
    parts = disk["options"]["partitions"]
    need(disk["devices"]["device"]["options"]["filename"] == raw)
    devices = install["devices"]
    need(set(devices) == {"disk"} and devices["disk"]["type"] == P+"loopback")
    device = devices["disk"]["options"]
    need(device["filename"] == raw and device["partscan"] is True)
    mounts = install["mounts"]
    need([m["target"] for m in mounts] == ["/", "/boot", "/boot/efi"])
    need(len({m["partition"] for m in mounts}) == 3)
    preparatory = stages[2:pos-2]
    need(all(s["type"] in (P+"mkfs.ext4", P+"mkfs.fat", P+"mkdir") for s in preparatory))
    for mount, fs in zip(mounts, ("ext4", "ext4", "fat"), strict=True):
        need(mount["source"] == "disk" and mount["type"] == P+fs)
        n = mount["partition"]
        need(type(n) is int and 1 <= n <= len(parts))
        part = parts[n-1]
        need(part["start"] > 0 and part["size"] > 0)
        need((part["type"].lower() == ESP) == (fs == "fat"))
        mk, = [s for s in preparatory if s["type"] == P+"mkfs."+fs and
               all(s["devices"]["device"]["options"][k] == part[k] for k in ("start", "size"))]
        need(mk["devices"]["device"]["type"] == P+"loopback")
        need(mk["devices"]["device"]["options"]["filename"] == raw)
    passed("GPT_EXT4_ROOT_BOOT_FAT_ESP")

    for n, target in enumerate(("mount://-/", "mount://-/boot/")):
        stage = stages[pos-2+n]
        need(stage["type"] == P+"selinux" and stage["devices"] == devices)
        need(stage["mounts"] == mounts[:n+1])
        need(stage["options"] == {"file_contexts": "input://tree/"+CONTEXTS, "target": target})
        need(stage["inputs"] == {"tree": {"type": P+"tree", "origin": P+"pipeline",
                                         "references": ["name:build"]}})
    passed("PLANNED_TARGETED_LABELS_BEFORE_INSTALL")
    qcow, = pipes["qcow2"]["stages"]
    need(qcow["type"] == P+"qemu")
    need(qcow["options"]["format"]["type"] == "qcow2")
    need(qcow["options"]["filename"] == "disk.qcow2")
    need(qcow["inputs"] == {"image": {"type": P+"files", "origin": P+"pipeline",
                                      "references": {"name:image": {"file": raw}}}})
    passed("QCOW2_PLAN_ONLY_NO_DISK")


if __name__ == "__main__":
    try:
        with Path(sys.argv[1]).open("rb") as f:
            validate(f.read(2**20 + 1), sys.argv[2], lambda label: print("PASS", label))
    except Exception:
        sys.exit("BLOCKED PLAN_VALIDATION")
