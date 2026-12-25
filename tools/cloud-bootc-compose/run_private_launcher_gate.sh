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
11a42a5761f02805ac76f778d91642f7cbb0909f068ce9bbd8676fa87b88795a  boot.py
fb71821d6a24cbfb9a9c83ac73b444310fd6ecc99decd932418970a3a5e0580d  plasma.py
b995a4e6cba8dc3f6ff7e7c4085542fe24b20b0fb4e4f36cc90db7317999b5db  launcher_profile.py
911cdadbac221219f5f2055652373d3aad8bfbabdacf449eca6f9cc3cb1214b4  launcher_observations.py
405ade53d394390c71ec1449553bc662b94962f3fd4fd987579edbf293f53e5c  launcher_session.py.in
97e329f24eef34975bb2fad8a5d1a2d1061eead7c1dbd30a02512bc5bc538c18  test_launcher_observations.py
cd8e981dd878a787ed97aa253f6415dec8cb5498ccaa4eedbbdfc21df3f47a35  test_launcher_profile.py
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
  for reason in GUEST SESSION ENTRY FRESH DISPATCH LISTENER BROWSER DOCUMENT ACCESSIBILITY HISTORY AI CHANGED RECEIPT \
      OBS_HOME OBS_BRIDGE OBS_ISOLATION OBS_SESSION OBS_ENTRY OBS_FRESH OBS_ATSPI OBS_CLOCK OBS_DISPATCH \
      OBS_RECHECK OBS_PROCS OBS_DOCUMENT OBS_HISTORY OBS_AI HOST HOST_OR_DESKTOP; do
    if printf 'BLOCKED LAUNCHER_%s\n' "$reason" | cmp -s - "$receipt"; then
      printf 'BLOCKED PRIVATE_LAUNCHER_%s\n' "$reason" >&3
      exit 1
    fi
  done
fi
printf '%s\n' 'BLOCKED PRIVATE_LAUNCHER_RECEIPT' >&3
exit 1
