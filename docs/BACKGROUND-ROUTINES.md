# Background routines on Dusk (preview)

The optional per-user timer checks saved routines and posts due items to the local Today list. It does not run an AI model, use the network, open Workbench, or send notifications. It runs only while your existing systemd user manager is active. It does not wake or run a powered-off PC. Once the user manager is active again, the routine’s existing missed-run policy applies.

The timer is off by default. Open Workbench once to create its private state directory, then save a routine there. The timer uses the standard state directory for your user manager; it does not follow a custom `--state-dir` passed to Workbench. If you set `XDG_STATE_HOME`, make sure it is the same in your shell and your systemd user manager before using the commands below.

To enable background routines on a Dusk build that includes the timer:

```sh
state="${XDG_STATE_HOME:-$HOME/.local/state}/ai-linux-os"
test -d "$state" && (umask 077; touch -- "$state/background-routines.enabled") &&
    systemctl --user enable --now dusk-routine.timer
```

To turn them off:

```sh
state="${XDG_STATE_HOME:-$HOME/.local/state}/ai-linux-os"
rm -f -- "$state/background-routines.enabled"
systemctl --user disable --now dusk-routine.timer
```

Turning the timer off stops future timer activations without deleting routines or Today entries. A tick that already started can finish. If the timer is off, Workbench’s existing foreground checks still run while Workbench is open. When background checks are enabled, an idle timer checks once per minute; it does not keep a Python process running.

On Linux the installed unit's fixed `--state-dir … run-due --quiet` invocation
does not load the desktop, browser or HTTP server. If another process holds a
conflicting database lock, this background tick waits up to 750 ms at each
SQLite lock wait, then returns temporary failure (75). The next scheduled
minute can try again; a failed commit does not leave a partial Today entry or
advance its routine. Interactive database operations retain their normal wait.
This is not a guarantee that the entire service always completes within 20 s.
