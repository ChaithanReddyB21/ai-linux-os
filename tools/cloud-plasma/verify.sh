#!/usr/bin/env bash
# Test-only Linux guest; never pointed at a real disk or a developer checkout.
set -euo pipefail
umask 077
[[ ${AIOS_RUNNER:-} == github-hosted && ${RUNNER_OS:-} == Linux &&
   ${GITHUB_REPOSITORY:-} == ChaithanReddyB21/ai-linux-os &&
   ${GITHUB_REF:-} == refs/heads/cloud-plasma-verify &&
   ${GITHUB_ACTOR:-} == ChaithanReddyB21 &&
   ( ${GITHUB_EVENT_NAME:-} == push || ${GITHUB_EVENT_NAME:-} == workflow_dispatch ) ]] ||
    { echo "Only the dedicated hosted test branch is supported."; exit 2; }
[[ $(id -u) != 0 && ${GITHUB_SHA:-} =~ ^[a-f0-9]{40}$ ]] || exit 2
cd "$GITHUB_WORKSPACE"
[[ "$(git rev-parse HEAD)" == "$GITHUB_SHA" ]]
base=quay.io/fedora/fedora-kinoite@sha256:447a48a902055630daa595912468d04172439470fcb0c6ecb3560c5f47a6496a
[[ "$(tr -d '\r' < os/Containerfile | awk '$1 == "FROM" {print $2}')" == "$base" ]]
stage=$(mktemp -d "$RUNNER_TEMP/plasma.XXXXXXXXX")
scripts="$GITHUB_WORKSPACE/tools/cloud-plasma"
ctr="aios-guest-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
pod=(sudo -n podman)
guard_space() {
    local kib
    kib=$(df -Pk "$1" | awk 'END {print $4}')
    (( kib >= $2 * 1024 )) || { echo "Not enough free space: $kib KiB; need $2 MiB at this stage."; exit 1; }
}
# Fresh runner only. Never reclaim installed tools, mount physical drives or
# register a persistent runner. Reserve space for the 7.41 GB unpacked base,
# temporary layers, and a compressed non-release test root.
guard_space /var 12288
guard_space "$stage" 5120
python3 -B os/build.py smoke
tag=$(python3 -B os/build.py check | awk '/^Source check passed:/ {print $NF}')
[[ "$tag" =~ ^localhost/ai-linux-os:dev-[0-9a-f]{16}$ ]] || exit 1
timeout -k 15s 820s python3 -B os/build.py image
guard_space "$stage" 4608
# This stopped container's writable layer is disposable. No mounts from the
# runner are exposed to its commands. It gets neither secrets nor networking.
"${pod[@]}" run --name "$ctr" --network=none --pull=never --image-volume=ignore \
    --entrypoint /usr/bin/bash "$tag" -euc '
    test -x /usr/bin/kwin_wayland
    test -x /usr/bin/plasmashell
    test -x /usr/bin/startplasma-wayland
    test -x /usr/libexec/plasma-dbus-run-session-if-needed
    test -x /usr/bin/gdbus
    test -x /usr/bin/ai-linux-os
    test -f /usr/lib/ai-linux-os/BUILD-INFO.json
    test -f /usr/share/applications/ai-linux-os.desktop
    mkdir -p /var/home
    useradd -m -U -u 18042 -d /var/home/ci-view -s /usr/bin/bash ci-view
    test -d /var/home/ci-view
    mkdir -p /etc/systemd/system/multi-user.target.wants
    ln -s ../aios-check.service /etc/systemd/system/multi-user.target.wants/aios-check.service
    ln -s /dev/null /etc/systemd/system/getty@tty1.service
    ln -s /dev/null /etc/systemd/system/serial-getty@ttyS0.service
    ln -s /dev/null /etc/systemd/system/serial-getty@ttyS1.service
    '
"${pod[@]}" cp "$scripts/aios-check.service" "$ctr:/etc/systemd/system/aios-check.service"
"${pod[@]}" cp "$scripts/session.sh" "$ctr:/usr/libexec/aios-ci-session"
root=$("${pod[@]}" mount "$ctr")
trap '"${pod[@]}" unmount "$ctr" >/dev/null || true' EXIT
[[ "$root" = /* && "$root" != / && "$root" == */merged ]] || exit 1
# Copy exactly the boot files from the verified image. Refuse absent support
# instead of substituting the runner's kernel or a graphical mock.
sudo -n /bin/bash -euc '
    shopt -s nullglob
    dirs=("$1"/usr/lib/modules/*/vmlinuz)
    [[ ${#dirs[@]} == 1 ]]
    dir=${dirs[0]%/vmlinuz}
    test "${dir##*/}" = 7.3.8-300.fc45.x86_64
    test "$(sha256sum "$dir/vmlinuz" | cut -d" " -f1)" = 905e668aae669e60dfc70fd247f3c51df1ab0cebe5e3ba9c09d6744c1bbc70cf
    install -m644 "$dir/vmlinuz" "$2/kernel"
    for mod in squashfs overlay; do
        files=("$dir"/kernel/fs/*/"$mod".ko.xz)
        [[ ${#files[@]} == 1 ]]
        xz -dc "${files[0]}" > "$2/$mod.ko"
        chmod 644 "$2/$mod.ko"
    done
    test -d "$1/var/home/ci-view"
    test -s "$1/etc/systemd/system/aios-check.service"
    chmod 644 "$1/etc/systemd/system/aios-check.service" "$1/usr/libexec/aios-ci-session"
    sha256sum "$1/usr/lib/ai-linux-os/BUILD-INFO.json" | cut -d" " -f1 > "$2/payload.sha"
    chmod 644 "$2/payload.sha"
' bash "$root" "$stage"
payload=$(cat "$stage/payload.sha")
[[ "$payload" =~ ^[a-f0-9]{64}$ && "${tag##*-}" == "${payload:0:16}" ]]
# Keep only the visible root, not the base image's duplicate OSTree store.
# A soft limit on output is enforced by a file-size rlimit on the packer.
sudo -n timeout -k 10s 420s prlimit --fsize=4294967296:4294967296 -- mksquashfs \
    "$root" "$stage/root.sqfs" -noappend -no-progress -processors 2 -mem 768M \
    -comp zstd -Xcompression-level 3 -e sysroot/ostree/repo/objects .containerenv
sudo -n chmod 644 "$stage/root.sqfs"
"${pod[@]}" unmount "$ctr" >/dev/null
trap - EXIT
guard_space "$stage" 384
cd "$stage"
mkdir -p rd/{bin,dev,proc,sys,run,newroot}
install -m755 "$(command -v busybox)" rd/bin/busybox
install -m755 "$scripts/init" rd/init
install -m644 overlay.ko squashfs.ko rd/
(cd rd && find . -print0 | cpio --null -o -H newc --owner=0:0) > initrd
sha256sum kernel initrd root.sqfs
timeout -k 12s 620s prlimit --fsize=16777216:16777216 -- /usr/bin/python3 -I -B "$scripts/capture.py" "$payload"
