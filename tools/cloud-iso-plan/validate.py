#!/usr/bin/env python3
"""Read-only Dusk F45 generic-iso plan check. Never run a build or accept a disk.

Contract: osbuild/image-builder 4b4f9e2cad717c0962854752d2e9b149b6ac9e41
(pkg/image/container_based_iso.go, pkg/manifest/{os_from_container,iso_tree,
efi_boot_tree,iso_bootloaders,iso,build}.go and the bootc-generic data).
Call with the two local Podman *image IDs*, obtained independently of the JSON.
An exact plan match says nothing about the contents or provenance of the images.
"""
import json
import os
import re
import stat
import sys

LIMIT = 1 << 20
INSTALLER = "localhost/dusk-installer:fedora45-v1"
DUSK = "localhost/ai-linux-os:dev-121b2bc29264ef4a"
KERNEL = "7.3.8-300.fc45.x86_64"
LABEL = "DUSK_F45_X86_64"
ROOT = "root=live:CDLABEL=" + LABEL
EFI = "images/efiboot.img"
P = "org.osbuild."
STORE = P + "containers-storage"


def require(ok, code):
    if not ok:
        raise ValueError(code)


def unique(items):
    obj = dict(items)
    require(len(items) == len(obj), "DUPLICATE_KEY")
    return obj


def invalid_number(_):
    raise ValueError("INVALID_NUMBER")


def same(actual, expected):
    # JSON bool and integer values are not interchangeable, even for 0/1.
    return json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


def images(iid, tag):
    return {"images": {"type": STORE, "origin": P + "source",
                       "references": {iid: {"name": tag}}}}


def tree(name, key="tree"):
    return {key: {"type": P + "tree", "origin": P + "pipeline",
                  "references": ["name:" + name]}}


def stage(kind, options, **fields):
    return {"type": P + kind, "options": options, **fields}


def menu(efi):
    # Generic-iso serializes these fallback opts unconditionally. Never let
    # GRUB use them: no default/test/troubleshooting/FIPS entries or variable
    # expansion in the single literal custom entry. Inspect the final cfg too.
    options = {
        "kernel": {"dir": "/images/pxeboot",
                   "opts": [ROOT, "rd.live.image", "quiet", "rhgb", "enforcing=0"]},
        "product": {"name": "Fedora Linux", "version": "45"},
        "isolabel": LABEL, "install": False, "test": False, "troubleshooting": False,
        "custom": [{"name": "Install Dusk (offline)",
                    "linux": f"/images/pxeboot/vmlinuz {ROOT} rd.live.image enforcing=1 inst.webui",
                    "initrd": "/images/pxeboot/initrd.img"}],
        "config": {"timeout": 5},
    }
    if efi:
        options.update(architectures=["X64"], vendor="fedora")
    return stage("grub2.iso" if efi else "grub2.iso.legacy", options)


def iso_tree(serial):
    excludes = [
        "boot/efi/.*", "boot/grub2/.*", "boot/config-.*", "boot/initramfs-.*",
        "boot/loader/.*", "boot/symvers-.*", "boot/System.map-.*",
        "usr/lib/sysimage/rpm/.*", "var/lib/rpm/.*", "var/lib/yum/.*", "var/lib/dnf/.*",
    ]
    paths = [{"from": f"input://tree/lib/modules/{KERNEL}/{src}",
              "to": "tree:///images/pxeboot/" + dst}
             for src, dst in (("vmlinuz", "vmlinuz"), ("initramfs.img", "initrd.img"))]
    loop = {"type": P + "loopback", "options": {"filename": EFI, "size": 40960}}
    locked = {**loop, "options": {**loop["options"], "lock": True}}
    return [
        stage("mkdir", {"paths": [{"path": x} for x in ("/images", "/images/pxeboot", "/LiveOS")]}),
        stage("copy", {"paths": paths}, inputs=tree("os-tree")),
        stage("chmod", {"items": {"/images/pxeboot/" + f: {"mode": "0644"}
                                  for f in ("vmlinuz", "initrd.img")}}),
        stage("squashfs", {"filename": "LiveOS/squashfs.img", "compression": {"method": "zstd"},
                           "exclude_paths": excludes}, inputs=tree("os-tree")),
        menu(False),
        stage("grub2.inst", {"filename": "images/eltorito.img", "platform": "i386-pc",
                             "core": {"type": "mkimage", "partlabel": "gpt", "filesystem": "iso9660"},
                             "prefix": {"path": "/boot/grub2"}}),
        stage("truncate", {"filename": EFI, "size": "20971520"}),
        stage("mkfs.fat", {"volid": serial}, devices={"device": locked}),
        stage("copy", {"paths": [{"from": "input://root-tree/", "to": "mount://-/"}]},
              inputs=tree("efiboot-tree", "root-tree"), devices={"-": loop},
              mounts=[{"name": "-", "type": P + "fat", "source": "-", "target": "/"}]),
        stage("copy", {"paths": [{"from": "input://root-tree/EFI", "to": "tree:///"}]},
              inputs=tree("efiboot-tree", "root-tree")),
        stage("discinfo", {"basearch": "x86_64", "release": "45"}),
    ]


def validate(raw, installer_id, payload_id):
    for iid in (installer_id, payload_id):
        require(isinstance(iid, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", iid), "IMAGE_ID")
    require(installer_id != payload_id, "SAME_IMAGE")
    require(isinstance(raw, bytes) and 0 < len(raw) <= LIMIT, "PLAN_SIZE")
    doc = json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                     parse_float=invalid_number, parse_constant=invalid_number)
    require(isinstance(doc, dict) and set(doc) == {"version", "sources", "pipelines"}
            and doc["version"] == "2", "FORMAT")
    require(doc["sources"] == {STORE: {"items": {installer_id: {}, payload_id: {}}}}, "SOURCES")
    pipes = doc["pipelines"]
    require(isinstance(pipes, list) and len(pipes) == 5
            and all(isinstance(p, dict) and isinstance(p.get("name"), str) for p in pipes),
            "PIPELINES")
    named = unique([(p["name"], p) for p in pipes])
    require(list(named) in (["build", "os-tree", "efiboot-tree", "bootiso-tree", "bootiso"],
                            ["build", "efiboot-tree", "os-tree", "bootiso-tree", "bootiso"]),
            "ORDER")

    deploy = stage("container-deploy", {"remove-signatures": True},
                   inputs=images(installer_id, INSTALLER))
    labels = stage("selinux", {
        "file_contexts": "etc/selinux/targeted/contexts/files/file_contexts",
        "exclude_paths": ["/sysroot"],
        "labels": {"/usr/bin/" + b: "system_u:object_r:install_exec_t:s0"
                   for b in ("ostree", "mount", "umount")},
    })
    require(same(named["build"], {"name": "build", "runner": P + "fedora45",
                                  "stages": [deploy, labels]}), "BUILDER")

    def check(name, stages, reason):
        require(same(named[name], {"name": name, "build": "name:build", "stages": stages}), reason)

    copy_payload = stage("skopeo", {"destination": {"type": "containers-storage"}},
                         inputs=images(payload_id, DUSK))
    check("os-tree", [deploy, copy_payload], "OFFLINE_PAYLOAD")
    check("efiboot-tree", [menu(True)], "EFI_MENU")
    # The FAT serial is random. No other image/device parameter is inferred from input.
    try:
        serial = named["bootiso-tree"]["stages"][7]["options"]["volid"]
    except (IndexError, TypeError, KeyError) as exc:
        raise ValueError("EFI_VOLUME") from exc
    require(isinstance(serial, str) and re.fullmatch("[0-9A-Fa-f]{8}", serial), "EFI_VOLUME")
    check("bootiso-tree", iso_tree(serial), "BOOT_TREE")
    check("bootiso", [
        stage("xorrisofs", {
            "filename": "install.iso", "volid": LABEL, "sysid": "LINUX", "isolevel": 3,
            "efi": EFI, "grub2mbr": "/usr/lib/grub/i386-pc/boot_hybrid.img",
            "boot": {"image": "images/eltorito.img", "catalog": "boot.cat"},
        }, inputs=tree("bootiso-tree")),
        stage("implantisomd5", {"filename": "install.iso"}),
    ], "EXPORT")


def read_plan(path):
    # Linux only. Refuse symlinks, pipes and special files; do not wait on a writer.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and 0 < st.st_size <= LIMIT, "FILE")
        raw = f.read(LIMIT + 1)
        require(len(raw) == st.st_size, "FILE_SIZE")
        return raw


def main(args):
    if len(args) != 3 or not sys.platform.startswith("linux"):
        return "BLOCKED USAGE: validate.py PLAN_JSON INSTALLER_IMAGE_ID DUSK_IMAGE_ID (Linux)"
    try:
        validate(read_plan(args[0]), args[1], args[2])
    except (ValueError, OSError, RecursionError, OverflowError):
        return "BLOCKED ISO_PLAN_VALIDATION"
    print("PASS DUSK_TWO_INPUT_GENERIC_ISO_PLAN_ONLY_NO_MEDIA_OR_BOOT")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

