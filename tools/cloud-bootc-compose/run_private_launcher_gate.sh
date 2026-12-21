#!/usr/bin/env bash
# Owner-side gate for an already admitted disposable Dusk disk. No upload.
set -Eeuo pipefail
umask 077
exec 3>&1 >/dev/null 2>&1
gate=HOST
trap 'printf "BLOCKED PRIVATE_LAUNCHER_%s\n" "$gate" >&3' ERR
(( EUID != 0 ))
here="$(realpath -e "$(dirname "${BASH_SOURCE[0]}")")"
cd "$here"
gate=TOOLS
sha256sum --check --status <<'PINS'
971a3cb64f53c9f170ba5c2d049db739987d77d3f97a8118b8fdd62732c06ed3  boot.py
d668c344745a7383a6375ddd5611d71d676049c35e0c2f006dc18f043a85d050  plasma.py
31b50abf2630dc118c0114fbddb053897f4168a352f7ea4af7e7a53a087f0818  launcher_profile.py
911cdadbac221219f5f2055652373d3aad8bfbabdacf449eca6f9cc3cb1214b4  launcher_observations.py
cf82204242939cfbe146459a34ae24dbc78e2c56e2734580b0e8dc16514dcdc9  launcher_session.py.in
97e329f24eef34975bb2fad8a5d1a2d1061eead7c1dbd30a02512bc5bc538c18  test_launcher_observations.py
eea157055feeb0dcfdec8002b6c59b017fdb029b18c7f58aa368c51f06f811db  test_launcher_profile.py
PINS
for name in boot.py plasma.py launcher_profile.py launcher_observations.py launcher_session.py.in test_launcher_observations.py test_launcher_profile.py; do
  [[ -f "$name" && ! -L "$name" && -O "$name" && $(stat -c %h "$name") == 1 ]]
  mode=$(stat -c %a "$name"); [[ "$mode" =~ ^[0-7]{3,4}$ ]]
  (( (8#$mode & 022) == 0 ))
done
gate=PREFLIGHT
runner=(env -i PATH=/usr/bin:/bin HOME="$here" /usr/bin/python3 -I -B)
expected='PASS STATIC_REGISTERED_LAUNCH_PROFILE NO_VM'
[[ "$(timeout 30 "${runner[@]}" "$here/launcher_profile.py" --preflight 3>&-)" == "$expected" ]]
if [[ $# == 1 && $1 == --preflight ]]; then
  printf '%s\n' "$expected" >&3
  exit 0
fi
gate=ADMISSION
[[ $# == 3 && $1 == --test-only && $2 == /* && $3 =~ ^[a-f0-9]{64}$ ]]
stage=$2; want=$3
[[ ${stage##*/} =~ ^dusk\.[A-Za-z0-9]{8}$ ]]
[[ $(realpath -e "$stage") == "$stage" && -d "$stage" && -O "$stage" && $(stat -c %a "$stage") == 700 ]]
disk=$stage/out/dusk/dusk.qcow2
[[ $(realpath -e "$disk") == "$disk" && -f "$disk" && -O "$disk" && $(stat -c %h "$disk") == 1 ]]
mode=$(stat -c %a "$disk"); [[ "$mode" =~ ^[0-7]{3,4}$ ]]
(( (8#$mode & 022) == 0 ))
sha() { timeout 180 sha256sum -- "$disk" | cut -d' ' -f1; }
[[ $(sha) == "$want" ]]
receipt=$(mktemp "$stage/launcher-receipt.XXXXXXXX")
trap 'rm -f -- "$receipt"' EXIT
gate=VM
rc=0
timeout -k 30 1500 "${runner[@]}" "$here/launcher_profile.py" --test-only "$stage" >"$receipt" 3>&- || rc=$?
gate=BASE_RECHECK
[[ $(sha) == "$want" ]]
pass='PASS PRIVATE_REGISTERED_KDE_WORKBENCH ACTIVE_FIREFOX_DOCUMENT AI_OFF BASE_UNCHANGED'
gate=RECEIPT
if (( rc == 0 )) && printf '%s\n' "$pass" | cmp -s - "$receipt"; then
  printf '%s\n' "$pass" >&3
  exit 0
fi
if (( rc == 124 || rc == 137 )); then
  printf '%s\n' 'BLOCKED PRIVATE_LAUNCHER_DEADLINE' >&3
  exit 1
fi
if (( rc != 0 )); then
  for reason in GUEST SESSION ENTRY FRESH DISPATCH LISTENER BROWSER DOCUMENT ACCESSIBILITY HISTORY AI CHANGED RECEIPT HOST HOST_OR_DESKTOP; do
    if printf 'BLOCKED LAUNCHER_%s\n' "$reason" | cmp -s - "$receipt"; then
      printf 'BLOCKED PRIVATE_LAUNCHER_%s\n' "$reason" >&3
      exit 1
    fi
  done
fi
printf '%s\n' 'BLOCKED PRIVATE_LAUNCHER_RECEIPT' >&3
exit 1
