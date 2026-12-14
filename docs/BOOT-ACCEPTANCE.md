# Disposable VM acceptance: AI Linux OS

**Not a boot report.** Run this checklist once per artifact. A staged Python
package, a container build and a disk checksum are three different results.
None proves that Plasma boots. Leave every unrun gate marked **NOT RUN**.

## 1. Establish the inputs

From a clean source tree with Python 3.12+ (use `python3` on Linux):

```text
python -B -m unittest discover -s tests -p "test_image_source.py" -v
python -B os/build.py check
python -B os/build.py smoke
python -B os/build.py plan
```

Record the full `localhost/ai-linux-os:dev-…` source tag from this checkout.
The tests stage reviewed source, compare the normalized manifest and exercise
the CLI in temporary state. Disk tests use **synthetic bytes** and mock the
privileged commands. A source tag is not an OCI digest or a disk checksum.

Follow [BUILD-IMAGE](BUILD-IMAGE.md) on a separate Linux builder. Save its
versions, immutable base digest, build log (redacted), final artifact SHA-256
and the source tag alongside your private test record. Stop on any mismatch,
skipped required check, builder error or unexpected fallback. Do not reuse a
disk that already contains another test's state.

## 2. Isolate the guest

On the builder, with the guest off, compare `sha256sum` of the artifact to
the build output. For QCOW2, run the following on the disposable copy,
substituting its actual path:

```sh
qemu-img info -f qcow2 --output=json ./test-copy.qcow2
qemu-img check -f qcow2 ./test-copy.qcow2
```

Reject a wrong checksum, format error, external data or backing file, or any
consistency error. Use UEFI with fresh guest-only variables, x86-64, 4 vCPUs
and 8 GiB RAM for this test. Record the actual settings. **No** network
adapter, shared folders, clipboard integration, host drive, physical device
passthrough, host credentials or unattended install.

- **QCOW2:** attach only the disposable copy. Sign in as `tester` using the
  disposable password chosen at build time. Do not record it.
- **ISO:** attach only the installer as optical media and one empty virtual
  disk. Stop if the installer chooses a destination without confirmation,
  any other disk appears, or an online account is required. Install only to
  the disposable virtual disk; create a regular test user. Eject the ISO and
  boot the installed system. Reaching the installer is not an installed boot.

## 3. Verify the booted system

In **guest** Konsole as the regular test user:

```sh
id -u
cat /etc/os-release
uname -m
uname -r
printf '%s / %s\n' "$XDG_CURRENT_DESKTOP" "$XDG_SESSION_TYPE"
test -d /sys/firmware/efi && echo "UEFI present"
bootc status --json
command -v ai-linux-os
```

Require nonzero UID, the expected Fedora release and x86_64, a usable KDE
Plasma session, UEFI, the intended booted deployment, and
`/usr/bin/ai-linux-os`. Test typing in Konsole, display scaling, opening
Dolphin and switching windows before opening Workbench. If bootc inspection
needs privileges, have the guest administrator verify the deployment; mark
it **BLOCKED** until verified. Never run Workbench as root.

### Check the installed bytes, not just the UI

In Konsole, replace the value below with the **independently recorded**
source tag from step 1. This checks each shipped runtime file, the executable,
both desktop entries, the optional Dusk files and the copied icon. The Containerfile is a build input,
not an installed file.

```sh
EXPECTED_TAG='paste-the-complete-source-tag-here' python3 -I - <<'PY'
import hashlib, json, os
from pathlib import Path

root = Path("/usr/lib/ai-linux-os")
raw = (root / "BUILD-INFO.json").read_bytes()
tag = "localhost/ai-linux-os:dev-" + hashlib.sha256(raw).hexdigest()[:16]
if tag != os.environ["EXPECTED_TAG"]:
    raise SystemExit("FAIL: unexpected source manifest")
manifest = json.loads(raw)
sources = manifest["sources"]
checks = {root / name.removeprefix("payload/"): sha
          for name, sha in sources.items() if name.startswith("payload/")}
checks[Path("/usr/bin/ai-linux-os")] = sources["ai-linux-os"]
checks[Path("/usr/share/applications/ai-linux-os.desktop")] = sources["ai-linux-os.desktop"]
checks[Path("/usr/share/icons/hicolor/scalable/apps/ai-linux-os.svg")] = sources["payload/ui/mark.svg"]
checks[Path("/usr/share/applications/ai-linux-os-agent-desk.desktop")] = sources["desktop/plasma/ai-linux-os-agent-desk.desktop"]
for name in ("layout.js", "Dusk.png"):
    checks[Path("/usr/share/ai-linux-os/dusk") / name] = sources["desktop/plasma/" + name]
for path, sha in checks.items():
    if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        raise SystemExit(f"FAIL: unexpected file {path}")
print("Installed file hashes match:", tag, manifest["base"])
PY
```

Fail if a required file is absent or changed, the tag differs or the printed
base differs from the planned digest. This is a consistency check against the
recorded build, **not** publisher authentication.

### Optional Dusk checks

Verify the stock panel and wallpaper remain unchanged at first login. Test
[preview, opt-in and undo](PLASMA-LAYOUT.md) in a separate disposable account
or guest snapshot. Capture the **whole screen** after both panels settle,
not just the desktop background. Confirm that the dock icon and Agent Desk
menu entry open the expected loopback URL ending in `/#agent-desk`. Check
that the icon is not a generic document and that the status view cannot start
a control session. Stop Workbench with Ctrl+C between launches. Log out and
back in to check persistence. Record these separately from build-time checks.

## 4. Exercise Workbench offline and reboot

1. In guest Konsole run `ai-linux-os status`. Expect valid JSON, available
   routines and usage, empty Today on a fresh user, disabled API use, no
   settled calls, and an unavailable Agent Desk without a verified backend.
   No login, key, host input control or external request is needed.
2. Run the commands below. Expect one entry titled **Boot marker**, and
   the state directory owned by your guest user with mode `700`.

   ```sh
   ai-linux-os add-today "Boot marker"
   ai-linux-os status
   stat -c '%U %a %n' "${XDG_STATE_HOME:-$HOME/.local/state}/ai-linux-os"
   ```

3. Open **AI Linux OS Workbench** from KDE, not from a development checkout.
   A terminal and browser should open automatically. Confirm the terminal URL
   matches the browser's `http://127.0.0.1:PORT/`, the page has styles, and
   Today shows the marker. In a second terminal replace `PORT` with the
   printed number and run `ss -ltnp 'sport = :PORT'`. Only the Workbench
   listener on `127.0.0.1` should appear. Fail on a wildcard, LAN or external
   address. Do not capture raw browser status responses or session tokens.
4. Add a task named **From KDE** in the UI. Confirm `ai-linux-os status`
   shows it exactly once. Set a routine named **One poll** for two minutes
   ahead using the time zone shown in the form, on the correct weekday.
   Leave Workbench running until at least 60 seconds after its due time.
   Refresh Today; expect exactly one **One poll** task. Run
   `ai-linux-os run-due` twice; neither call should create a duplicate.
5. Stop Workbench with Ctrl+C in its terminal. Repeat the `ss` check:
   no Workbench listener should remain. Restart from KDE, reload the newly
   opened tab, and verify all three tasks. Stop Workbench again. Reboot
   **the guest only**, log back in and check `ai-linux-os status` without
   a network connection. Expect the same tasks exactly once, no extra
   usage and the same source tag when repeating the installed-byte check.
   Do not expect polling while Workbench is closed.

If the UI, CLI or reboot loses or duplicates data, any tool requires root
for normal use, the desktop is unusable offline, or a step cannot be verified,
do **not** promote the artifact. Record the failing step without secrets;
keep the test disk private. VM acceptance does not qualify hardware, secure
boot, updates, battery life, desktop automation or user-data recovery.

## Test record — one per artifact

| Gate | Result (PASS / FAIL / BLOCKED / NOT RUN) | Evidence |
| --- | --- | --- |
| Source and staging | NOT RUN | checkout, tag, base digest, test counts |
| Artifact integrity | NOT RUN | target, checksum, builder versions, QCOW2 check if applicable |
| Guest isolation | NOT RUN | UEFI, CPU/RAM, devices, network off |
| Installed boot | NOT RUN | release, kernel, desktop, bootc deployment |
| Installed payload | NOT RUN | tag and hashes |
| Local-only operation | NOT RUN | status, launcher, listener and stop |
| Routines and persistence | NOT RUN | task counts before and after guest reboot |

Record tester, date and deviations. Do not mark a later gate PASS merely
because an earlier gate passed.
