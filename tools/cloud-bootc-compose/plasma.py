#!/usr/bin/env python3
"""Dusk installed desktop integration test. Only run on the project's fresh CI disk.

Uses the installed Plasma Login Manager's test-account autologin path on a new
disposable overlay. Not an interactive password test or a wallpaper/layout test.
A successful run captures a real framebuffer; only its digest is printed.
"""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import types

# Refuse to change the shared v3 host/guest trust contract accidentally.
PIN = "90e3be0dca6a1e2a531dabe7c938f5015d4ac176ff70f081c15ba964fb2eedb1"
source = Path(__file__).with_name("boot.py").read_bytes()
if hashlib.sha256(source).hexdigest() != PIN:
    sys.exit("FAIL PINNED_BOOT_HELPER")
base = types.ModuleType("boot")
exec(compile(source, "boot.py", "exec"), base.__dict__)
need = base.need
Failure = base.Failure
ACCOUNT = "duskkiosk"
# These two programs live in the test harness; neither is installed in the OS.
# Setup is fixed and is the only part needing administration *inside the VM*.
COMMON = r'''
import os, pathlib, subprocess, sys, stat, time, grp, pwd, re, hashlib, platform
P = pathlib.Path
user = "duskkiosk"
nonce = "HOST_NONCE"
def emit(s):
    print("DUSKDESK:" + nonce + ":" + s, flush=True)
def check(ok, stage):
    if not ok:
        emit("REJECT_" + stage)
        sys.exit(1)
    emit(stage)
def read(*cmd):
    return subprocess.check_output(cmd, text=True, timeout=20, stderr=subprocess.DEVNULL).strip()
def secure():
    return (P("/sys/fs/selinux/enforce").read_text().strip() == "1" and
            read("/usr/sbin/getenforce") == "Enforcing")
print("",flush=True)
'''
SETUP = COMMON + r'''
emit("BEGIN")
check(P("/sys/firmware/efi").is_dir() and platform.freedesktop_os_release()["ID"] == "fedora"
      and P("/run/ostree-booted").exists(), "UEFI_OSTREE")
check(secure(), "ENFORCING")
info = P("/usr/lib/ai-linux-os/BUILD-INFO.json")
check(info.is_file() and hashlib.sha256(info.read_bytes()).hexdigest().startswith("3d6ade96c4c4d888")
      and P("/usr/bin/ai-linux-os").is_file(), "DUSK")
check(P("/usr/bin/plasmalogin").is_file() and
      P("/usr/share/wayland-sessions/plasma.desktop").is_file(), "PLM_PRESENT")
def require_fixture(ok, reason):
    if not ok:
        emit("REJECT_" + reason)
        sys.exit(1)
# Use the primary config (higher priority than drop-ins). Preserve a known
# unmodified Fedora sample, refuse any other existing config in this test VM.
cfg = P("/etc/plasmalogin.conf")
tmp = P("/etc/.dusk-fixture-plasmalogin.conf")
cfgdir = P("/etc/plasmalogin.conf.d")
config = b"[Autologin]\n"
if os.path.lexists(cfg):
    st = cfg.lstat()
    require_fixture(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and st.st_nlink == 1
          and st.st_size == 1041 and not (st.st_mode & 0o022), "FEDORA_CONFIG")
    config = cfg.read_bytes()
    require_fixture(hashlib.sha256(config).hexdigest() ==
          "2f7ab358dc0ca8b3d54272a96c8dcfbf663bccfb9835ac455d9d2547b513c9d8",
          "FEDORA_CONFIG")
check(not any(p.pw_name == user for p in pwd.getpwall())
      and not any(g.gr_name == user for g in grp.getgrall())
      and not os.path.lexists("/var/home/" + user)
      and not os.path.lexists("/home/" + user)
      and not os.path.lexists(tmp)
      and not os.path.lexists(cfgdir / "99-dusk-kiosk-test.conf")
      and not cfgdir.is_symlink(), "FRESH_OVERLAY")
# useradd defaults to a locked password. Refuse an unexpected unlocked account.
read("/usr/sbin/useradd", "--no-log-init", "--create-home", "--user-group", "--shell", "/bin/bash", user)
u = pwd.getpwnam(user)
check(1000 <= u.pw_uid < 60000 and read("/usr/bin/passwd", "-S", user).split()[1] in ("L","LK")
      and set(os.getgrouplist(user, u.pw_gid)) == {u.pw_gid} and
      grp.getgrgid(u.pw_gid).gr_name == user, "NEW_LOCKED_USER")
# Disposable overlay only: preselect Dusk in a fresh local Plasma account.
def seed_dusk():
    def guard(ok):
        require_fixture(ok, "DUSK_LAYOUT")
    home = P(u.pw_dir)
    roots = (P("/home/duskkiosk"), P("/var/home/duskkiosk"))
    guard(user == "duskkiosk" and home in roots and not home.is_symlink())
    home = home.resolve(strict=True)
    guard(home in roots)
    def verify_dir(path):
        st = path.lstat()
        guard(stat.S_ISDIR(st.st_mode) and st.st_uid == u.pw_uid
              and not (st.st_mode & 0o022))
    verify_dir(home)
    def asset(name, digest):
        file = P("/usr/share/ai-linux-os/dusk") / name
        st = file.lstat()
        guard(stat.S_ISREG(st.st_mode) and st.st_uid == 0
              and not (st.st_mode & 0o022) and 0 < st.st_size <= 4194304)
        data = file.read_bytes()
        guard(hashlib.sha256(data).hexdigest() == digest)
        return data
    layout = asset("layout.js", "6e3df321391b76bfe38c8f87d55e5c8a4e132e208da32e79d28d7212bd8409a2")
    asset("Dusk.png", "67c79b6d472f92334e5b2b096d249868726c2b6cc3ae09e3a23bc409ffdb49d9")
    # Pin normalized image-builder bytes, not the checkout or a theme alias.
    # A successful session must still match the registered desktop entry below.
    for filename, size, digest in (
        ("/usr/share/applications/ai-linux-os-agent-desk.desktop", 364,
         "b0f94ae7e7ce12381a64b2ac1832b02573417c05fdfed87a5396f5fdfaf2462e"),
        ("/usr/share/icons/hicolor/scalable/apps/ai-linux-os.svg", 580,
         "539948f11d4f0a75efba7b29c7dd39e67d846caca179dc26dace0cb56493cb4d"),
    ):
        installed = P(filename)
        st = installed.lstat()
        guard(stat.S_ISREG(st.st_mode) and st.st_uid == 0
              and not (st.st_mode & 0o022) and st.st_size == size)
        guard(hashlib.sha256(installed.read_bytes()).hexdigest() == digest)
    # Refuse a same-ID override in the normal guest application/command locations.
    for directory in (home / ".local/share/applications",
                      home / ".local/share/flatpak/exports/share/applications",
                      P("/usr/local/share/applications"), P("/var/lib/flatpak/exports/share/applications"),
                      P("/usr/local/bin"), P("/usr/bin")):
        guard(not os.path.lexists(directory / "ai-linux-os-agent-desk.desktop"))
    end = b'})("preview");\n'
    guard(layout.endswith(end) and layout.count(end) == 1)
    apply = layout[:-len(end)] + b'})("apply");\n'
    apply += b"""(function () {
    const ds = desktops();
    for (var i = 0; i < ds.length; i++) {
        const d = ds[i];
        d.wallpaperPlugin = "org.kde.image";
        d.currentConfigGroup = ["Wallpaper","org.kde.image","General"];
        d.writeConfig("Image", "file:///usr/share/ai-linux-os/dusk/Dusk.png");
    }
})();
"""
    labels = []
    def directory(parent, name, exclusive=False):
        target = parent / name
        if exclusive or not os.path.lexists(target):
            target.mkdir(mode=0o700)
            os.chown(target, u.pw_uid, u.pw_gid, follow_symlinks=False)
            labels.append(str(target))
        verify_dir(target)
        return target
    def file(path, data):
        with path.open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(data)
            f.flush()
            os.fchown(f.fileno(), u.pw_uid, u.pw_gid)
            os.fsync(f.fileno())
        st = path.lstat()
        guard(stat.S_ISREG(st.st_mode) and st.st_nlink == 1
              and st.st_uid == u.pw_uid and st.st_gid == u.pw_gid
              and stat.S_IMODE(st.st_mode) == 0o600 and path.read_bytes() == data)
        labels.append(str(path))
    cfg = directory(home, ".config")
    # Select the packaged Dusk Night shell style on this fixture account only.
    # Do not switch global themes, overwrite user configs, or install assets.
    style = P("/usr/share/plasma/desktoptheme/dusk-night")
    for name, digest in (
        ("colors", "7be2b9fa3e48b12ea765a53510a4bc9e638e7053ba616e6ce5ebbcd6e35357bc"),
        ("metadata.json", "bbdaf5d9a87c00ea623b59accce0cad9de114b1579ef004c3e426ce4a73c6f80"),
        ("plasmarc", "3df0cc1771b6c3077d0dd342a845f02fd1e5db462775e51e66b2140e30561ffe"),
    ):
        asset_path = style / name
        st = asset_path.lstat()
        guard(stat.S_ISREG(st.st_mode) and st.st_uid == 0
              and not (st.st_mode & 0o022) and 0 < st.st_size <= 16384)
        guard(hashlib.sha256(asset_path.read_bytes()).hexdigest() == digest)
    guard(not os.path.lexists(cfg / "plasmarc")
          and not os.path.lexists(cfg / "plasma-org.kde.plasma.desktop-appletsrc")
          and not os.path.lexists(cfg / "kdeglobals"))
    root = home
    for name in (".local", "share", "plasma", "look-and-feel"):
        root = directory(root, name)
    pkg = directory(root, "org.dusk.fixture", True)
    scripts = directory(directory(pkg, "contents", True), "layouts", True)
    file(pkg / "metadata.json", b'{"KPackageStructure":"Plasma/LookAndFeel","KPlugin":{"Id":"org.dusk.fixture","Name":"Dusk test session","Version":"1.0"}}\n')
    file(scripts / "org.kde.plasma.desktop-layout.js", apply)
    file(cfg / "kdeglobals", b"[KDE]\nLookAndFeelPackage=org.dusk.fixture\n")
    file(cfg / "plasmarc", b"[Theme]\nname=dusk-night\n")
    read("/usr/sbin/restorecon", *labels)
try:
    seed_dusk()
except (OSError, subprocess.SubprocessError, ValueError, RuntimeError):
    require_fixture(False, "DUSK_LAYOUT")

# Fedora Plasma Welcome starts from kded. Seed only this fresh, locked
# test user's KConfig before login, never /etc/skel or the installed OS.
def seed_welcome():
    roots = (P("/home") / user, P("/var/home") / user)
    home = P(u.pw_dir)
    require_fixture(home in roots and home.resolve(strict=True) in roots, "WELCOME_CONFIG")
    def own_dir(path):
        st = path.lstat()
        require_fixture(stat.S_ISDIR(st.st_mode) and st.st_uid == u.pw_uid
                        and not st.st_mode & 0o022, "WELCOME_CONFIG")
    own_dir(home)
    directory = home.resolve(strict=True) / ".config"
    if not os.path.lexists(directory):
        directory.mkdir(mode=0o700)
        os.chown(directory, u.pw_uid, u.pw_gid, follow_symlinks=False)
    own_dir(directory)
    # Keep autolock enabled, but let this offline test session cover the
    # 950s readiness budget and the 180s stability window without input.
    settings = (
        ("plasma-welcomerc", b"[General]\nLastSeenVersion=6.8.0\nShowUpdatePage=false\nLiveEnvironment=false\n"),
        ("kscreenlockerrc", b"[Daemon]\nAutolock=true\nTimeout=25\n"),
        # Offline disposable account only: decline first-use wallet creation.
        ("kwalletrc", b"[Wallet]\nEnabled=false\n"),
    )
    for name, data in settings:
        target = directory / name
        with target.open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(data)
            f.flush()
            os.fchown(f.fileno(), u.pw_uid, u.pw_gid)
            os.fsync(f.fileno())
        read("/usr/sbin/restorecon", str(directory), str(target))
        st = target.lstat()
        require_fixture(stat.S_ISREG(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o600
                        and st.st_uid == u.pw_uid and st.st_gid == u.pw_gid
                        and st.st_nlink == 1 and target.read_bytes() == data, "WELCOME_CONFIG")
try:
    seed_welcome()
except (OSError, subprocess.SubprocessError, ValueError):
    require_fixture(False, "WELCOME_CONFIG")
updated = config.replace(b"[Autologin]\n",
                         b"[Autologin]\nUser=duskkiosk\nSession=plasma.desktop\nRelogin=false\n", 1)
require_fixture(updated != config, "CONFIG_SECTION")
with tmp.open("xb") as f:
    os.fchmod(f.fileno(), 0o644)
    f.write(updated)
    f.flush()
    os.fsync(f.fileno())
os.replace(tmp, cfg)
read("/usr/sbin/restorecon", str(cfg))
emit("FIXTURE_READY")
'''
# Observe from the test account, not from a shell pretending to be a login.
PROBES = ("USER_SESSION", "LOCAL_SEAT", "PLM_SERVICE", "RUNTIME", "WAYLAND_SOCKET",
          "SESSION_BUS", "KWIN", "SHELL", "KWIN_OUTPUT", "SHELL_LAYOUT", "DUSK_PANELS", "DUSK_WALLPAPER",
          "DUSK_THEME", "DUSK_DOCK_IDENTITY", "WELCOME_ABSENT", "REPEATED_SESSION")
SEAT_MISMATCHES = ("USER", "NAME", "TYPE", "CLASS", "SEAT", "ACTIVE", "REMOTE", "STATE",
                   "LOCKEDHINT", "LOCKED", "MISSING", "UNKNOWN")
UNIT_STATES = ("ACTIVE", "INACTIVE", "FAILED", "MISSING", "MASKED", "PENDING", "UNKNOWN")
# These are timeout diagnostics, never evidence that a session succeeded.
STARTUP = ("LOGINCTL_LIST", "LOGINCTL_SHOW", "USER_ROW_LOST") + tuple(
    f"NO_SESSION_GRAPHICS_{g}_PLM_{p}_CANGRAPHICAL_{seat}_NOLOGIN_{block}_GREETER_{seen}"
    for g in UNIT_STATES for p in UNIT_STATES
    for seat in ("YES", "NO", "UNKNOWN") for block in ("YES", "NO", "UNKNOWN")
    for seen in ("SEEN", "UNSEEN"))
OBSERVE = COMMON + "probes = " + repr(PROBES) + "\n" + r'''
u = pwd.getpwnam(user)
check(u.pw_uid == os.geteuid() and os.geteuid() >= 1000 and
      not any(int(l.split()[1],16) for l in P("/proc/self/status").read_text().splitlines()
              if l.startswith("CapEff:")), "OBSERVER_NONADMIN")
runtime = P("/run/user") / str(u.pw_uid)
os.environ["XDG_RUNTIME_DIR"] = str(runtime)
os.environ["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + str(runtime / "bus")
# Keep diagnostic progress separate from success evidence. A single failed
# sample still resets stability, even when that stage passed on an earlier try.
highest = 0
seat_problem = "UNKNOWN"
greeter_seen = False
login_op = None
waiting = probes[0]
def reached(name):
    global highest, waiting
    idx = probes.index(name)
    if idx == highest:
        print("DUSKPROBE:" + nonce + ":" + name, flush=True)
        highest += 1
    waiting = probes[min(idx + 1, len(probes) - 1)]
def seat():
    global login_op, greeter_seen, seat_problem
    # Report the closest local candidate only; a concurrent manager session
    # must not mask a locked Wayland seat or a wrong display-manager service.
    best = -1
    seat_problem = "UNKNOWN"
    login_op = "LOGINCTL_LIST"
    rows = read("/usr/bin/loginctl", "list-sessions", "--no-legend", "--no-pager")
    login_op = None
    for row in rows.splitlines():
        fields = row.split()
        # Positive hint only: older loginctl tables can omit the class column.
        if len(fields) >= 6 and fields[3] == "seat0" and fields[5] == "greeter":
            greeter_seen = True
        if len(fields) < 3 or fields[1:3] != [str(u.pw_uid),user] or not re.fullmatch(r"[a-zA-Z0-9]+", fields[0]):
            continue
        reached("USER_SESSION")
        login_op = "LOGINCTL_SHOW"
        data = read("/usr/bin/loginctl","show-session",fields[0],"--no-pager")
        login_op = None
        vals = dict(line.split("=",1) for line in data.splitlines() if "=" in line)
        expected = {"User":str(u.pw_uid),"Name":user,"Type":"wayland","Class":"user",
                    "Seat":"seat0","Active":"yes","Remote":"no","State":"active",
                    "LockedHint":"no"}
        mismatch = [k for k, v in expected.items() if vals.get(k) != v]
        if not mismatch:
            reached("LOCAL_SEAT")
            if vals.get("Service") == "plasmalogin-autologin":
                reached("PLM_SERVICE")
                return fields[0]
        score = len(expected) - len(mismatch)
        if score > best:
            best = score
            if mismatch:
                key = mismatch[0]
                seat_problem = ("MISSING" if key not in vals else
                                "LOCKED" if key == "LockedHint" and vals[key] == "yes"
                                else key.upper())
    if best == 9:
        # Some other same-UID row may have reset waiting to LOCAL_SEAT.
        reached("LOCAL_SEAT")
def wayland():
    return any(re.fullmatch(r"wayland-\d+", p.name) and p.is_socket() and
               p.stat().st_uid == u.pw_uid for p in runtime.glob("wayland-*"))
def bus(*args):
    return read("/usr/bin/busctl","--user","--timeout=12s","--no-pager","--auto-start=no","call",*args)
def live(name, path, exe):
    addr = ["org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus"]
    pid = bus(*addr, "GetConnectionUnixProcessID", "s", name)
    if not re.fullmatch(r"u [1-9][0-9]*", pid): return False
    proc = P("/proc") / pid[2:]
    if proc.stat().st_uid != u.pw_uid or (proc/"comm").read_text().strip() != exe: return False
    bus(name, path, "org.freedesktop.DBus.Peer", "Ping")
    return bus(*addr, "GetConnectionUnixProcessID", "s", name) == pid
# KDE 6.8: read the current KWin output and shell containments without changing
# the layout or starting a missing service. Never print connector or app data.
# This proves shell state only. The host must still inspect the actual scanout.
def has_output():
    value = bus("org.kde.KWin", "/KWin", "org.kde.KWin", "activeOutputName")
    return re.fullmatch(r's "(?![Pp]laceholder)[A-Za-z0-9_.-]{1,80}"', value) is not None
LAYOUT_QUERY = (
    'var ds = desktops(), found = false; '
    'for (var i = 0; i < ds.length; ++i) { '
    'if (ds[i].screen === 0 && ds[i].wallpaperPlugin === "org.kde.image") found = true; } '
    'print(screenCount === 1 && found && panelIds.length > 0 ? "READY" : "WAIT");'
)
def shell_layout():
    return bus("org.kde.plasmashell", "/PlasmaShell", "org.kde.PlasmaShell",
               "evaluateScript", "s", LAYOUT_QUERY) == 's "READY"'
# Plasma 6.8 scripting wrappers expose the live panel widgets. Select a
# wallpaper config group on the ephemeral wrapper only; never write settings.
DUSK_PANELS_QUERY = """
(function () {
    var ps = panels(), bar = false, dock = false;
    if (screenCount !== 1 || ps.length !== 2) return print("WAIT");
    for (var i = 0; i < ps.length; i++) {
        var p = ps[i], ids = p.widgetIds, types = [];
        if (p.screen !== 0) return print("WAIT");
        for (var j = 0; j < ids.length; j++) {
            var item = p.widgetById(ids[j]);
            if (!item || !item.type) return print("WAIT");
            types.push(item.type);
        }
        var prefix = "org.kde.plasma.";
        if (p.location === "top" && types.sort().join(",") ===
            ["digitalclock","kickoff","panelspacer","panelspacer","systemtray"]
            .map(function (name) { return prefix + name; }).join(",")) bar = true;
        if (p.location === "bottom" && types.length === 1 &&
            types[0] === prefix + "icontasks") dock = true;
    }
    print(bar && dock ? "READY" : "WAIT");
})();
"""
DUSK_WALLPAPER_QUERY = """
(function () {
    var ds = desktops(), found = false;
    for (var i = 0; i < ds.length; i++) {
        var d = ds[i];
        if (d.screen !== 0) continue;
        if (d.wallpaperPlugin !== "org.kde.image") return print("WAIT");
        d.currentConfigGroup = ["Wallpaper", "org.kde.image", "General"];
        var image = d.readConfig("Image", "");
        if (image !== "file:///usr/share/ai-linux-os/dusk/Dusk.png" &&
            image !== "/usr/share/ai-linux-os/dusk/Dusk.png") return print("WAIT");
        found = true;
    }
    print(screenCount === 1 && found ? "READY" : "WAIT");
})();
"""
# Plasma 6.8 exposes the shell's Plasma::Theme::themeName() via "theme".
# Read the runtime name, not plasmarc. This does not establish pixel colours.
DUSK_THEME_QUERY = 'print(typeof theme === "string" && theme === "dusk-night" ? "READY" : "WAIT");'
# Read the live applet config (not task pixels). Applet::readConfig chooses
# KConfig's conversion from the default type. [] can yield a Qt sequence,
# not a JS Array; use "" for the canonical raw QString, with no coercion.
DUSK_DOCK_QUERY = """
(function () {
    if (screenCount !== 1) return print("WAIT");
    var size = screenGeometry(0);
    if (!size || !(size.width >= 800 && size.height >= 540)) return print("WAIT");
    var id = "ai-linux-os-agent-desk.desktop";
    if (applicationExists(id) !== true) return print("WAIT");
    // A registered absolute KService entry may yield an empty path when Qt
    // tries to locate it as relative. In that case rely on the installed pins
    // and shadow checks instead; never accept a different returned path.
    var found = applicationPath(id);
    if (found !== "" && found !== "/usr/share/applications/" + id) return print("WAIT");
    var desired = ["preferred://filemanager", "preferred://browser"];
    function addIfPresent(name) {
        if (applicationExists(name) === true) desired.push("applications:" + name);
    }
    addIfPresent("org.kde.konsole.desktop");
    desired.push("applications:" + id);
    if (size.width >= 1120) {
        addIfPresent("org.kde.kate.desktop");
        addIfPresent("org.kde.discover.desktop");
    }
    addIfPresent("systemsettings.desktop");

    var ps = panels(), bottom = null;
    for (var i = 0; i < ps.length; i++) {
        var p = ps[i];
        if (p.location === "bottom" && p.screen === 0) {
            if (bottom || p.widgetIds.length !== 1) return print("WAIT");
            bottom = p.widgetById(p.widgetIds[0]);
            if (!bottom || bottom.type !== "org.kde.plasma.icontasks") return print("WAIT");
        }
    }
    if (!bottom) return print("WAIT");
    bottom.currentConfigGroup = ["General"];
    var actual = bottom.readConfig("launchers", "");
    print(typeof actual === "string" && actual === desired.join(",") ? "READY" : "WAIT");
})();
"""
def dusk_query(script):
    return bus("org.kde.plasmashell", "/PlasmaShell", "org.kde.PlasmaShell",
               "evaluateScript", "s", script) == 's "READY"'
def no_welcome():
    # Check only a fixed process name in the disposable test account.
    for entry in P("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid == u.pw_uid and (entry/"comm").read_text().strip() == "plasma-welcome":
                return False
        except (FileNotFoundError, ProcessLookupError):
            continue
    return True
def ready():
    global waiting, login_op
    login_op = None
    waiting = probes[0]
    try:
        sid = seat()
        if not sid: return None
        rt = runtime.lstat()
        if not stat.S_ISDIR(rt.st_mode) or rt.st_uid != u.pw_uid: return None
        reached("RUNTIME")
        if not wayland(): return None
        reached("WAYLAND_SOCKET")
        sock = (runtime / "bus").lstat()
        if not stat.S_ISSOCK(sock.st_mode) or sock.st_uid != u.pw_uid: return None
        reached("SESSION_BUS")
        if not live("org.kde.KWin","/KWin","kwin_wayland"): return None
        reached("KWIN")
        if not live("org.kde.plasmashell","/PlasmaShell","plasmashell"): return None
        reached("SHELL")
        if not has_output(): return None
        reached("KWIN_OUTPUT")
        if not shell_layout(): return None
        reached("SHELL_LAYOUT")
        if not dusk_query(DUSK_PANELS_QUERY): return None
        reached("DUSK_PANELS")
        if not dusk_query(DUSK_WALLPAPER_QUERY): return None
        reached("DUSK_WALLPAPER")
        if not dusk_query(DUSK_THEME_QUERY): return None
        reached("DUSK_THEME")
        if not dusk_query(DUSK_DOCK_QUERY): return None
        reached("DUSK_DOCK_IDENTITY")
        if not no_welcome(): return None
        reached("WELCOME_ABSENT")
        return sid
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
# Query only after a failed session poll, never on the normal success path.
# Map every result to constants. No status text, command output or IDs escape.
def unit_state(unit):
    try:
        text = read("/usr/bin/systemctl", "--system", "--no-pager", "show",
                    "--property=LoadState,ActiveState", unit)
        fields = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    except (OSError, subprocess.SubprocessError, ValueError):
        return "UNKNOWN"
    load = fields.get("LoadState")
    if load == "not-found": return "MISSING"
    if load == "masked": return "MASKED"
    if load != "loaded": return "UNKNOWN"
    return {"active": "ACTIVE", "inactive": "INACTIVE", "failed": "FAILED",
            "activating": "PENDING", "deactivating": "PENDING",
            "reloading": "PENDING"}.get(fields.get("ActiveState"), "UNKNOWN")
def can_graphical():
    try:
        value = read("/usr/bin/loginctl", "show-seat", "seat0", "--no-pager",
                     "--property=CanGraphical", "--value")
    except (OSError, subprocess.SubprocessError, ValueError):
        return "UNKNOWN"
    return {"yes": "YES", "no": "NO"}.get(value, "UNKNOWN")
# Read only aggregate guest display state. Never log connector identifiers, EDID,
# modes, session data, pixel values or stderr. This is not a success condition.
def drm_state():
    try:
        ports = [d for d in P("/sys/class/drm").iterdir()
                 if re.fullmatch(r"card[0-9]+-.+", d.name)]
        if not ports: return "NONE"
        if len(ports) != 1: return "MULTIPLE"
        port = ports[0]
        status = (port / "status").read_text().strip()
        if status == "disconnected": return "DISCONNECTED"
        if status != "connected": return "UNKNOWN"
        enabled = (port / "enabled").read_text().strip()
        if enabled == "disabled": return "DISABLED"
        if enabled != "enabled": return "UNKNOWN"
        try:
            power = (port / "dpms").read_text().strip().lower()
        except (OSError, ValueError):
            return "ENABLED"
        if power == "on": return "ON"
        if power in ("off", "standby", "suspend"): return "OFF"
        return "ENABLED"
    except (OSError, ValueError):
        return "UNKNOWN"
def nologin():
    state = "NO"
    for path in ("/run/nologin", "/etc/nologin"):
        try:
            P(path).stat()
            return "YES"
        except FileNotFoundError:
            continue
        except OSError:
            state = "UNKNOWN"
    return state
def timeout_reason():
    if login_op: return login_op
    if waiting == "LOCAL_SEAT": return "LOCAL_SEAT_" + seat_problem
    if waiting != "USER_SESSION": return waiting
    if highest: return "USER_ROW_LOST"
    return ("NO_SESSION_GRAPHICS_" + unit_state("graphical.target") +
            "_PLM_" + unit_state("plasmalogin.service") +
            "_CANGRAPHICAL_" + can_graphical() + "_NOLOGIN_" + nologin() +
            "_GREETER_" + ("SEEN" if greeter_seen else "UNSEEN"))
expiry = time.monotonic()+950
previous = None
while time.monotonic()<expiry:
    current = ready()
    if current and current == previous: break
    previous = current
    time.sleep(8 if current else 5)
else:
    emit("REJECT_" + timeout_reason())
    sys.exit(1)
reached("REPEATED_SESSION")
emit("PLM_LOCAL_WAYLAND")
emit("KWIN_SHELL_ALIVE")
check(secure(), "STILL_ENFORCING")
emit("FRAME_READY")
# Plasma can answer D-Bus before the desktop reaches the display. Keep
# verifying this same local session while the host samples the one head.
for _ in range(4):
    time.sleep(45)
    if ready() != current or not secure():
        check(False, "SESSION_STABLE")
emit("SESSION_STABLE")
emit("PLASMASHELL_THEME_DUSK_NIGHT")
emit("PLASMASHELL_DOCK_LAUNCHER_IDENTITY")
print("DUSKDISPLAY:" + nonce + ":" + can_graphical() + ":" + drm_state(), flush=True)
emit("DONE")
'''
STAGES = ("BEGIN","UEFI_OSTREE","ENFORCING","DUSK","PLM_PRESENT","FRESH_OVERLAY",
          "NEW_LOCKED_USER","FIXTURE_READY","OBSERVER_NONADMIN","PLM_LOCAL_WAYLAND",
          "KWIN_SHELL_ALIVE","STILL_ENFORCING","FRAME_READY","SESSION_STABLE",
          "PLASMASHELL_THEME_DUSK_NIGHT","PLASMASHELL_DOCK_LAUNCHER_IDENTITY","DONE")


def make_unit(nonce, setup):
    need(re.fullmatch("[0-9a-f]{32}", nonce), "NONCE")
    program = (SETUP if setup else OBSERVE).replace("HOST_NONCE", nonce)
    ordering = ("Wants=graphical.target\nBefore=display-manager.service plasmalogin.service\nAfter=local-fs.target plasma-setup.service\n"
                if setup else "After=dusk-fixture.service\nRequires=dusk-fixture.service\nSuccessAction=poweroff\n")
    service = ("Type=oneshot\nRemainAfterExit=yes\nTimeoutStartSec=180\n"
               if setup else "Type=exec\nUser=duskkiosk\nCapabilityBoundingSet=\nProtectSystem=strict\nProtectHome=read-only\n"
               "InaccessiblePaths=-/home -/var/home -/root\n")
    return ("[Unit]\nDescription=Disposable Dusk desktop integration test\n"
            "ConditionPathExists=!/etc/initrd-release\nConditionVirtualization=vm\n"
            + ordering + "FailureAction=poweroff\n[Service]\n" + service +
            "PrivateNetwork=yes\nNoNewPrivileges=yes\nStandardInput=data\nStandardInputData=" +
            base64.b64encode(program.encode()).decode() +
            "\nStandardOutput=tty\nTTYPath=/dev/ttyS1\nStandardError=journal\n"
            "ExecStart=/usr/bin/python3 -I -B -\n")


def arguments(accel, nonce):
    original = base.vm_args(accel, nonce, 1)
    # Reuse the accepted firmware, hardware, and strict single-overlay profile.
    args = original[:original.index("-smbios")]
    args[args.index("virtio-vga")] = "virtio-vga,id=dusk-screen"
    args += base.credential("systemd.extra-unit.dusk-fixture.service", make_unit(nonce, True))
    args += base.credential("systemd.extra-unit.dusk-observe.service", make_unit(nonce, False))
    args += base.credential("systemd.unit-dropin.multi-user.target",
                            "[Unit]\nWants=dusk-fixture.service dusk-observe.service\n")
    # Bound OEM strings, not just the subprocess argument vector length.
    prefix = "type=11,value="
    values = [args[i+1] for i, word in enumerate(args) if word == "-smbios"]
    need(len(values) == 3 and all(v.startswith(prefix) and v.isascii() for v in values), "FIRMWARE_SIZE")
    need(6 + sum(len(v)-len(prefix)+1 for v in values) <= 65535-8192, "FIRMWARE_SIZE")
    return args


def markers(raw, nonce, final=False):
    need(len(raw) < 65536, "SERIAL_VOLUME")
    prefix = "DUSKDESK:" + nonce + ":"
    diag = "DUSKPROBE:" + nonce + ":"
    lines = [s.removesuffix("\r") for s in raw.decode("ascii","replace").split("\n")]
    probes = [s[len(diag):] for s in lines if s.startswith(diag)]
    need(tuple(probes) == PROBES[:len(probes)], "INVALID_PROBES")
    tokens = [s[len(prefix):] for s in lines if s.startswith(prefix)]
    for i, token in enumerate(tokens):
        need(i < len(STAGES), "EXTRA_MARKER")
        if i == STAGES.index("PLM_LOCAL_WAYLAND") and token.startswith("REJECT_"):
            for label in SEAT_MISMATCHES:
                if token == "REJECT_LOCAL_SEAT_" + label:
                    # The prefix was checked above. Use only trusted constants.
                    last = PROBES[len(probes)-1] if probes else "NONE"
                    raise Failure("NOT_READY_LOCAL_SEAT_" + label + "_AFTER_" + last)
            allowed = PROBES + STARTUP
            if token[7:] in allowed:
                raise Failure("NOT_READY_" + allowed[allowed.index(token[7:])])
        if i == STAGES.index("FRESH_OVERLAY") and token == "REJECT_FEDORA_CONFIG":
            raise Failure("SETUP_FEDORA_CONFIG")
        if i == STAGES.index("FIXTURE_READY") and token == "REJECT_DUSK_LAYOUT":
            raise Failure("SETUP_DUSK_LAYOUT")
        if i == STAGES.index("FIXTURE_READY") and token == "REJECT_WELCOME_CONFIG":
            raise Failure("SETUP_WELCOME_CONFIG")
        if i == STAGES.index("FIXTURE_READY") and token == "REJECT_CONFIG_SECTION":
            raise Failure("SETUP_CONFIG_SECTION")
        need(token == STAGES[i], "NO_" + STAGES[i])
    if final and len(tokens) < len(STAGES):
        raise Failure("NO_" + STAGES[len(tokens)])
    return tokens


def blank_label(raw, nonce):
    # Only use this for an otherwise valid, still blank frame. Preserve the
    # generic failure for missing, malformed, repeated or foreign evidence.
    prefix = "DUSKDISPLAY:" + nonce + ":"
    rows = [line[len(prefix):] for line in raw.decode("ascii", "replace").splitlines()
            if line.startswith(prefix)]
    if len(rows) == 1:
        for seat in ("YES", "NO", "UNKNOWN"):
            for drm in ("NONE", "MULTIPLE", "DISCONNECTED", "DISABLED", "ENABLED", "ON", "OFF", "UNKNOWN"):
                if rows[0] == seat + ":" + drm:
                    return "BLANK_FRAME_SEAT_" + seat + "_DRM_" + drm
    return "BLANK_FRAME"


def frame_check(buf):
    header = re.match(rb"P6\n([1-9]\d{1,4}) ([1-9]\d{1,4})\n255\n", buf)
    need(header, "FRAME_FORMAT")
    w, h = [int(n) for n in header.groups()]
    pixels = buf[header.end():]
    need(800 <= w <= 4096 and 540 <= h <= 2560 and len(pixels) == w*h*3, "FRAME_SIZE")
    # Reject blank output, not a substitute for a human visual review.
    sample = [pixels[idx:idx+3] for idx in range(0, len(pixels), 3*53)]
    need(len(set(sample)) >= 64, "BLANK_FRAME")
    return w, h, hashlib.sha256(buf).hexdigest()


# The guest remains logged in for at least 180s after FRAME_READY. Recheck
# the same seat, live KWin/shell and enforcing mode around this whole window.
OFFSETS = (0, 45, 95, 145)
SHOTS = tuple(f"screendump-{i}" for i in range(1, len(OFFSETS)+1))
REPLIES = ("qmp_capabilities", "cont") + SHOTS


def monitor_bytes(path):
    with path.open("rb") as stream:
        data = stream.read(1024 * 1024)
    need(len(data) < 1024 * 1024, "QMP failure")
    return data


def acknowledgments(data, sent, final=False):
    # Poll only complete records. Never accept a duplicate, a response for a
    # future command, a nonempty return or an acknowledgment after shutdown.
    if not final:
        data = data[:data.rfind(b"\n")+1]
    count = 0
    ended = False
    for line in data.splitlines():
        if not line.strip():
            continue
        msg = json.loads(line)
        need(type(msg) is dict and "error" not in msg, "QMP failure")
        if "id" in msg or "return" in msg:
            need(not ended and count < 2 + sent and
                 msg == {"id": REPLIES[count], "return": {}}, "NO_SCREEN_ACK")
            count += 1
        elif msg.get("event") == "SHUTDOWN":
            ended = True
    if final:
        need(sent == len(SHOTS) and count == len(REPLIES), "NO_SCREEN_ACK")
    return count


def peripheral_detail(frame, w, h):
    # Call only on a validated P6 frame. A colourful centred window on an
    # otherwise empty screen passes the global palette test. Require detail
    # in two separated strips so a lone cursor cannot rescue it. This only
    # rejects poor candidates; the final image still needs visual review.
    start = len(frame) - 3*w*h
    def varied(x0, x1, y0, y1):
        colours = set()
        for y in range(h*y0//100, h*y1//100, 4):
            for x in range(w*x0//100, w*x1//100, 4):
                i = start + 3*(y*w + x)
                colours.add(frame[i:i+3])
                if len(colours) > 4:
                    return True
        return False
    bands = ((2, 8, 15, 85), (92, 98, 15, 85), (30, 70, 0, 6), (30, 70, 92, 100))
    return sum(varied(*band) for band in bands) >= 2


def pick_frame(work):
    # Inspect every candidate. Only blank or flat-surround frames may be
    # skipped; malformed or unsafe files always abort the entire attempt.
    # Never print paths, samples or unselected hashes.
    chosen = None
    reason = "BLANK_FRAME"
    for i in range(1, len(SHOTS)+1):
        path = work / f"desktop-{i}.ppm"
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            raise Failure("FRAME_MISSING") from None
        with os.fdopen(fd, "rb") as source:
            st = os.fstat(fd)
            need(stat.S_ISREG(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o600 and
                 st.st_uid == os.geteuid() and st.st_nlink == 1 and
                 st.st_size < 32*1024*1024, "FRAME_MISSING")
            frame = source.read(st.st_size + 1)
            need(len(frame) == st.st_size, "FRAME_SIZE")
        try:
            w, h, _ = frame_check(frame)
        except Failure as error:
            if str(error) != "BLANK_FRAME":
                raise
        else:
            if peripheral_detail(frame, w, h):
                chosen = frame
            else:
                reason = "FLAT_SURROUND"
    need(chosen is not None, reason)
    return chosen


def run_guest(work, nonce):
    accel = "kvm" if os.access("/dev/kvm", os.R_OK | os.W_OK) else "tcg"
    args = arguments(accel, nonce)
    serial = work / "serial"
    serial.write_bytes(b"")
    diag, qmp = work / "errors", work / "monitor"
    with qmp.open("wb") as out, diag.open("wb") as err:
        proc = subprocess.Popen(args, cwd=work, stdin=subprocess.PIPE, stdout=out, stderr=err)
        def command(which, args=None, reply_id=None):
            data = {"execute":which, "id":reply_id or which}
            if args: data["arguments"] = args
            proc.stdin.write(json.dumps(data).encode() + b"\n")
            proc.stdin.flush()
        try:
            command("qmp_capabilities")
            command("cont")
            until = time.monotonic() + 1600
            sent = 0
            start = last = None
            witnessed = False
            while proc.poll() is None:
                need(time.monotonic() < until, "GUEST_TIMEOUT")
                # Read ACKs first, then the complete serial lines. Require the
                # last ACK while the guest is still inside the stable window.
                count = acknowledgments(monitor_bytes(qmp), sent)
                with serial.open("rb") as stream:
                    raw = stream.read(65536)
                need(len(raw) < 65536, "SERIAL_VOLUME")
                complete = raw[:raw.rfind(b"\n")+1]
                if ("DUSKDESK:" + nonce + ":FRAME_READY").encode() in complete:
                    stages = markers(complete, nonce)
                    if stages and stages[-1] == "FRAME_READY":
                        now = time.monotonic()
                        if start is None:
                            start = now
                        if count == len(REPLIES):
                            witnessed = True
                        elif (sent < len(SHOTS) and count == sent + 2 and
                              OFFSETS[sent] <= now - start < 180 and
                              (last is None or now - last >= 40)):
                            name = f"desktop-{sent+1}.ppm"
                            need(not os.path.lexists(work / name), "FRAME_MISSING")
                            command("screendump", {"filename":name, "device":"dusk-screen",
                                                   "head":0}, SHOTS[sent])
                            sent += 1
                            last = now
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if proc.poll() is None:
                proc.terminate()
                try: proc.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            proc.stdin.close()
    log = monitor_bytes(qmp)
    acknowledgments(log, sent)
    base.validate_shutdown(log, proc.returncode, diag.read_bytes())
    print("PASS GUEST_POWEROFF NO_QMP_STORAGE_FAULTS", flush=True)
    markers(serial.read_bytes(), nonce, True)
    acknowledgments(log, sent, final=True)
    need(witnessed, "NO_SCREEN_ACK")
    return pick_frame(work)


def verify(disk, output=None):
    need(os.geteuid() != 0, "NONADMIN_HOST")
    need(not output or not os.path.lexists(output), "EXISTING_FRAME")
    base.check_header(disk)
    disk = disk.resolve(strict=True)
    info = json.loads(base.image("info","-f","qcow2","--output=json",disk))
    need(info["format"] == "qcow2" and not info.get("snapshots") and
         "backing-filename" not in info and not info.get("encrypted") and
         "data-file" not in info["format-specific"]["data"], "NONSTANDALONE")
    base.image("check","-f","qcow2",disk)
    digest = base.digest(disk)
    with tempfile.TemporaryDirectory(prefix="dusk-desktop-",dir="/tmp") as name:
        work = Path(name)
        shutil.copyfile(base.OVMF / "OVMF_CODE_4M.fd", work / "code.fd")
        shutil.copyfile(base.OVMF / "OVMF_VARS_4M.fd", work / "vars.fd")
        overlay = work / "overlay.qcow2"
        base.image("create","-f","qcow2","-F","qcow2","-b",disk,overlay)
        nonce = secrets.token_hex(16)
        try:
            frame = run_guest(work, nonce)
            w,h,checksum = frame_check(frame)
        except Failure as exc:
            if str(exc) == "BLANK_FRAME":
                raw = (work / "serial").read_bytes()
                need(len(raw) < 65536, "SERIAL_VOLUME")
                raise Failure(blank_label(raw, nonce)) from None
            raise
        finally:
            base.image("check","-f","qcow2",overlay)
            need(base.digest(disk)==digest, "BASE_CHANGED")
            print("PASS OVERLAY_CHECK BASE_UNCHANGED",flush=True)
    if output:
        with output.open("xb") as f:
            f.write(frame)
            f.flush()
            os.fsync(f.fileno())
        need(base.digest(output)==checksum, "FRAME_COPY")
    print("PASS PLM_KIOSK_WAYLAND KWIN_SHELL ENFORCING SESSION_STABLE")
    print("PASS PLASMASHELL_THEME_DUSK_NIGHT")
    print("PASS PLASMASHELL_DOCK_LAUNCHER_IDENTITY")
    print(f"PASS QMP_FRAME {w}x{h} SHA256 {checksum}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("disk",type=Path)
    parser.add_argument("--frame",type=Path,help="new private .ppm file, never a public CI artifact")
    opts = parser.parse_args()
    os.umask(0o077)
    try:
        verify(opts.disk,opts.frame)
    except Failure as e:
        sys.exit("FAIL " + str(e))
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as e:
        sys.exit("FAIL " + type(e).__name__)
