"""Optional Dusk Glass test profile for a *disposable* installed-system fixture.

Use only in the private, owner-gated compose handoff. Verified guest evidence
includes the shell's reported style, the panel layout and a stable framebuffer,
not perceptual blur, rendered colors/contrast, or speed.
"""
from contextlib import redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import re
import stat
import sys
from types import ModuleType

PLASMA_SHA = "f7b50bdc89d64fd116742d4e27af2acf4c048e25f997d768f2598174881bd754"
STOCK = "PLASMASHELL_THEME_BREEZE_DARK"
GLASS = "PLASMASHELL_THEME_DUSK_GLASS"
# PR #14, dbf486817914f807a38532d185104fa09ae0fe7d. Use the actual files,
# not a configurable digest list or a theme that just shares the plugin ID.
COMMON_SVG = "99606310f189c9569a6d54cfb025c6c8cfd2db0ea8538939c640ddb31bad9b48"
ASSETS = (
    ("colors", "06abce9f44c86321778f32c310594bf0c168450d7ffc457e48c3f90afdd21121"),
    ("metadata.json", "2d277323f75a1625875b88ed1555d071b191c23d077def991085e55dfdc42396"),
    ("plasmarc", "a831316f4486b6cf213a22da8fb5e193d332a7d09b009b0deb392292fcae2354"),
    ("widgets/panel-background.svg", COMMON_SVG),
    ("solid/widgets/panel-background.svg", COMMON_SVG),
    ("translucent/widgets/panel-background.svg", "9a1c24e4b96ab1c44ad476184e8fa3269a08e01ae541f7bb097e569d0a7f7605"),
    ("opaque/widgets/panel-background.svg", "5b040e6996ac0d7a23822704db4ea4ad79ca0864f8b1299eb08984bcdd959176"),
)
# Called by the root-only fixture before the locked guest user's first login.
# Check intermediate parents as well as files so a linked widgets/ is rejected.
VERIFY = '''    for override in (home / ".local/share/plasma/desktoptheme/dusk-glass",
                     P("/usr/local/share/plasma/desktoptheme/dusk-glass")):
        guard(not os.path.lexists(override))
    for rel, digest in ASSET_PINS:
        path = style / rel
        for parent in path.parents:
            st = parent.lstat()
            guard(stat.S_ISDIR(st.st_mode) and st.st_uid == 0 and not (st.st_mode & 0o022))
        st = path.lstat()
        guard(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and not (st.st_mode & 0o022)
              and 0 < st.st_size <= 262144)
        guard(hashlib.sha256(path.read_bytes()).hexdigest() == digest)
'''.replace("ASSET_PINS", repr(ASSETS))


def replace(text, old, new, n=1):
    if text.count(old) != n:
        raise ValueError("PINNED_PROFILE_SHAPE")
    return text.replace(old, new)


def profile_source(raw):
    if hashlib.sha256(raw).hexdigest() != PLASMA_SHA:
        raise ValueError("PINNED_PLASMA_PROFILE")
    src = raw.decode("utf-8")
    src = replace(src, 'style = P("/usr/share/plasma/desktoptheme/breeze-dark")',
                  'style = P("/usr/share/plasma/desktoptheme/dusk-glass")\n' + VERIFY.rstrip())
    src = replace(src, r'name=breeze-dark\n', r'name=dusk-glass\n')
    src = replace(src, 'theme === "breeze-dark"', 'theme === "dusk-glass"')
    # Exactly three sites: guest emission, host-expectation list, final report.
    return replace(src, STOCK, GLASS, 3)


def build_profile():
    path = Path(__file__).with_name("plasma.py")
    m = ModuleType("disposable_dusk_glass")
    m.__file__ = str(path)
    # The original boot-helper pin, timeout bounds and VM policy are retained.
    exec(compile(profile_source(path.read_bytes()), str(path), "exec"), m.__dict__)
    return m


PASS = "PASS PRIVATE_GLASS_ACTIVE ASSETS_PINNED WAYLAND_STABLE BASE_UNCHANGED"
FIXED = (
    "PASS GUEST_POWEROFF NO_QMP_STORAGE_FAULTS",
    "PASS OVERLAY_CHECK BASE_UNCHANGED",
    "PASS PLM_KIOSK_WAYLAND KWIN_SHELL ENFORCING SESSION_STABLE",
    "PASS " + GLASS,
    "PASS PLASMASHELL_DOCK_LAUNCHER_IDENTITY",
)


def admit_receipt(text):
    if type(text) is not str or len(text) > 1024 or not text.endswith("\n"):
        raise ValueError("GLASS_RECEIPT")
    lines = text[:-1].split("\n")
    if len(lines) != 6 or tuple(lines[:-1]) != FIXED:
        raise ValueError("GLASS_RECEIPT")
    frame = re.fullmatch(r"PASS QMP_FRAME ([0-9]{3,4})x([0-9]{3,4}) SHA256 [0-9a-f]{64}", lines[-1])
    if not frame:
        raise ValueError("GLASS_RECEIPT")
    w, h = map(int, frame.groups())
    if not (800 <= w <= 4096 and 540 <= h <= 2560):
        raise ValueError("GLASS_RECEIPT")


def verify_private(profile, stage):
    st = stage.lstat()
    if (stage != stage.resolve(strict=True)
            or not re.fullmatch(r"dusk\.[A-Za-z0-9]{8}", stage.name)
            or not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid()
            or stat.S_IMODE(st.st_mode) != 0o700):
        raise ValueError("GLASS_STAGE")
    disk = stage / "out/dusk/dusk.qcow2"
    st = disk.lstat()
    if disk != disk.resolve(strict=True) or not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid():
        raise ValueError("GLASS_DISK")
    # Deliberately never give the verifier an output path. Even the private
    # framebuffer digest, dimensions and internal failure details stay here.
    output = io.StringIO()
    with redirect_stdout(output):
        profile.verify(disk)
    admit_receipt(output.getvalue())


def issue(error, profile):
    # Only trusted verifier errors with exact known values, never exception
    # text, paths, guest IDs, framebuffer properties or raw serial lines.
    if not isinstance(error, profile.Failure) or len(error.args) != 1:
        return "HOST"
    code = error.args[0]
    if type(code) is not str:
        return "HOST"
    if code == "SETUP_DUSK_LAYOUT":
        return "SETUP"
    if code == "NOT_READY_DUSK_THEME":
        return "THEME"
    if code in ("NOT_READY_KWIN_OUTPUT", "NOT_READY_SHELL", "NOT_READY_DUSK_DOCK_IDENTITY",
                "NOT_READY_DUSK_PANELS", "NOT_READY_DUSK_WALLPAPER"):
        return "DESKTOP"
    if code in ("NO_SCREEN_ACK", "FRAME_MISSING", "FRAME_FORMAT", "FRAME_SIZE", "FLAT_SURROUND"):
        return "FRAME"
    if code == "BLANK_FRAME" or re.fullmatch(
            r"BLANK_FRAME_SEAT_(?:YES|NO|UNKNOWN)_DRM_"
            r"(?:NONE|MULTIPLE|DISCONNECTED|DISABLED|ENABLED|ON|OFF|UNKNOWN)", code):
        return "FRAME"
    if code == "GUEST_TIMEOUT":
        return "DEADLINE"
    return "HOST"


def main(argv):
    if not sys.flags.isolated or not sys.dont_write_bytecode or os.geteuid() == 0:
        raise ValueError("GLASS_HOST")
    profile = build_profile()
    if argv == ["--preflight"]:
        for accel in ("tcg", "kvm"):
            args = profile.arguments(accel, "a" * 32)
            if args[args.index("-nic") + 1] != "none" or any(
                    name in args for name in ("-netdev", "-fsdev", "-virtfs", "-chardev", "-usb")):
                raise ValueError("GLASS_INTERFACES")
        print("PASS STATIC_GLASS_PROFILE NO_VM")
    elif len(argv) == 2 and argv[0] == "--test-only":
        os.umask(0o077)
        try:
            verify_private(profile, Path(argv[1]))
        except profile.Failure as e:
            print("BLOCKED GLASS_" + issue(e, profile))
            return 1
        print(PASS)
    else:
        raise ValueError("GLASS_ARGS")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception:
        print("BLOCKED GLASS_HOST")
        sys.exit(1)
