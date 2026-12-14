#!/usr/bin/bash
# Executed by systemd as one non-admin, throwaway user in this guest only.
set -euo pipefail
[[ $(id -u) == 18042 && ${XDG_RUNTIME_DIR:-} == /run/user/18042 ]]
[[ $(uname -r) == 7.3.8-300.fc45.x86_64 ]]
grep -qx ID=fedora /usr/lib/os-release || grep -qx 'ID="fedora"' /usr/lib/os-release
for ((n=0; n<45; n++)); do [[ ! -S "$XDG_RUNTIME_DIR/bus" ]] || break; sleep 1; done
[[ -S "$XDG_RUNTIME_DIR/bus" ]]
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
export XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=KDE
payload=$(sha256sum /usr/lib/ai-linux-os/BUILD-INFO.json | cut -c1-64)
[[ "$payload" =~ ^[0-9a-f]{64}$ ]]
/usr/bin/ai-linux-os --state-dir "$XDG_RUNTIME_DIR/state" status |
  python3 -I -B -c 'import json,sys; sys.exit(0 if {"version","agent","usage","routines"} <= json.load(sys.stdin).keys() else 1)'
printf '\nAIOS_APP_READY %s\n' "$payload" >&2
owner_pid() {
    local name=$1 exe=$2 response pid
    response=$(timeout 5s gdbus call --session --dest org.freedesktop.DBus \
      --object-path /org/freedesktop/DBus --method org.freedesktop.DBus.GetConnectionUnixProcessID "$name") || return 1
    [[ "$response" =~ ^\(uint32\ ([0-9]+),\)$ ]] || return 1
    pid=${BASH_REMATCH[1]}
    [[ $(readlink -e "/proc/$pid/exe") == "/usr/bin/$exe" &&
       $(stat -c %u "/proc/$pid") == 18042 ]] || return 1
    printf '%s' "$pid"
}
wayland_socket() {
    local path
    for path in "$XDG_RUNTIME_DIR"/wayland-[0-9]*; do
        [[ ! -S "$path" || ! -O "$path" ]] || return 0
    done
    return 1
}
probe() {
    local good=0 plasma kwin
    for ((i=1; i<=240; i++)); do
        sleep 2
        if [[ $(loginctl show-session self -p Active --value) == yes &&
              $(loginctl show-session self -p Type --value) == wayland &&
              $(loginctl show-session self -p Seat --value) == seat0 &&
              $(loginctl show-session self -p VTNr --value) == 1 ]] &&
           wayland_socket &&
           ! pgrep -x -u 18042 'ksplashqml|kscreenlocker_g' >/dev/null &&
           plasma=$(owner_pid org.kde.plasmashell plasmashell) &&
           kwin=$(owner_pid org.kde.KWin kwin_wayland) &&
           timeout 5s gdbus introspect --session --dest org.kde.plasmashell --object-path /PlasmaShell |
               grep -F 'org.kde.PlasmaShell' >/dev/null; then
            good=$((good+1))
            if ((good >= 5)); then
                printf '\nAIOS_PLASMA_ACTIVE %s %s %s %s\n' "$payload" "$plasma" "$kwin" "$good" >&2
            fi
        else
            good=0
        fi
    done
}
probe &
exec /usr/libexec/plasma-dbus-run-session-if-needed /usr/bin/startplasma-wayland 2>&1
