# Dusk: optional Plasma 6 panels

Dusk is a native Plasma panel script, not a desktop simulation. Its default
mode prints a plan and makes **no panel changes**. Nothing installs it at login.
It does not change wallpaper, theme, keyboard shortcuts, or the user's existing
panel configuration. Plasma panels apply across activities.

- **Top:** a full-width slim panel with Kickoff, a clock flanked by two
  expanding spacers, and the system tray. Plasma's spacers compensate for
  unequal edge contents; no hard-coded left offset. The clock uses local time
  with the date beside it and no seconds. Tight screens get shorter dates.
- **Bottom:** an always-visible, centered, content-sized floating icon task
  manager. Preferred files and browser launchers remain available without AI.
  Additional pins depend on installed applications; the Agent Desk shortcut
  falls back to Workbench and is omitted if neither is installed.
- **Appearance:** heights scale with Plasma's grid unit. Panel translucency is
  a request to the selected theme, not a forced blur. No wallpaper, additional
  processes, animations, polling, or web assets are introduced by the layout.

## Pair Windward with graphite panels (optional)

To soften the bright bar against Windward's night sky, open **System Settings**,
search for **Plasma Style**, note the current style, choose **Breeze Dark** and
apply. Choose *Plasma Style*, not *Global Theme*: this changes Plasma surfaces
(including the dock, tray and popups) without replacing the panel layout,
application colour scheme or wallpaper. If the style isn't installed, skip
this step. Restore the previous style from the same page to undo.

The disposable desktop proof requests this style only for its new locked
test account. A written preference isn't proof of rendering: on the next
desktop boot, inspect the clock and tray for contrast, the centered dock
for legibility, and the Agent Desk icon at normal and enlarged display scale.
The console layout itself still never writes theme settings.

## Select Windward independently

The original [Windward artwork](../desktop/plasma/Dusk.png) is an optional
2560 × 1440 wallpaper. Keep your current wallpaper if you prefer. In a
guest built from this recipe, open Plasma's desktop wallpaper settings,
choose **Image**, add `/usr/share/ai-linux-os/dusk/Dusk.png` and select it.
To undo, select your previous wallpaper. Neither selecting the wallpaper
nor applying the panels triggers the other. The editable
[SVG](../desktop/plasma/Dusk.svg) is a source asset; the build uses the
verified PNG directly, without an external renderer or network request.

## Try the panels on a disposable Plasma 6 account or in a VM

1. Start in a clean Plasma 6 session. In a guest built from this recipe the
   script is at `/usr/share/ai-linux-os/dusk/layout.js`. From source, use the
   repository copy. No extra desktop extensions are needed.
2. Press **Alt+F2**, type **desktop console**, and open Plasma's scripting
   console. Load or paste the entire reviewed [layout script](../desktop/plasma/layout.js).
   Run the unchanged script. Check the printed plan: it targets screen 0 and
   needs at least 800 × 540 logical pixels and both horizontal edges free.
3. Stop here if the reported screen or launcher list is wrong. A stock bottom
   panel counts as a conflict. To test without replacing it, use Edit Mode to
   move it to a side in the disposable session, then preview again. No panel
   needs to be deleted. Plasma may place the new panels across all activities.
4. Only if the plan has no blockers and you want the changes, edit the last
   line **in the console only** from `})("preview");` to `})("apply");`
   and run it. Note the two new panel IDs. Another run should refuse the now
   occupied edges. If a widget fails to load, the script attempts to remove
   only panels created during that invocation; check Edit Mode for leftovers.
5. Check clock centering as tray icons appear, dock fit with running apps, the
   launcher and calendar, keyboard navigation, display scaling, and layout
   after logout/login. If needed, use Edit Mode to adjust panel height or set
   an opaque background for contrast. At very narrow widths a crowded tray or
   long localized date may demand a shorter date or larger screen.
6. **Undo:** in Edit Mode remove only the new top bar and bottom dock you
   identified in step 4. Restore any panel you manually moved. Do not delete
   the Plasma configuration or reset the entire desktop.

## Agent Desk is a Workbench view

On a build with this feature, the Workbench launcher includes **Open Agent Desk
status** in its desktop actions. If your Plasma menu doesn't show actions, use
`/usr/bin/ai-linux-os --open-agent-desk`. In a source checkout, use
`python3 -B -m aios --state-dir .state/desk-test --open-agent-desk`.
This opens the local **read-only** Agent Desk view at a loopback URL ending
in `/#agent-desk`. The command starts the normal Workbench server, including
the local scheduler. Stop it in the terminal with **Ctrl+C**. If Workbench is
already running, use its Agent Desk tab rather than launching a second copy.
It is not a second desktop, an AI session, or a grant to control the PC.

This recipe installs a separate [Agent Desk launcher](../desktop/plasma/ai-linux-os-agent-desk.desktop)
as `/usr/share/applications/ai-linux-os-agent-desk.desktop`. Check that
`/usr/bin/ai-linux-os --help` lists `--open-agent-desk` before testing it.
To use it without Dusk, find **Agent Desk** in the application menu and
pin it manually if desired. Unpin it to undo. Earlier image builds do not
gain this launcher by selecting a wallpaper or running the panel script.

## Optional Dusk Glass panel style

On an image containing the `dusk-glass` style, open **System Settings → Colors
& Themes → Plasma Style**. Note the currently selected style; choose **Dusk Glass**
and **Apply**. To undo, select the previous style and apply it again. Selecting
a Plasma Style does not replace your wallpaper, create panels, enable a timer,
or change Workbench. There is no automatic first-login activation.

The standard and opaque panel assets are opaque. The translucent variant uses
a tinted panel with a dark center; Plasma/KWin decides which asset and effects
to use. This package does not enable compositor effects globally. No installed
guest screenshot, blur, battery, performance, or rendered contrast result is
established by the package or its static tests.

## Validation boundaries

Run `python3 -B -m unittest discover -s tests -p test_plasma_layout.py -v`
from the project root. The JavaScript fixture requires Node and validates the
actual console script against an in-memory API model, including occupied
edges, application fallback, partial failure and repeat application. The CLI
test opens a real local server socket with browser handoff mocked. These tests
do not render Plasma, exercise desktop service registration, or prove a boot.

A disposable Plasma session rendered the two panels and Windward PNG using
a test-only layout override. That session was not a build of this integrated
recipe. Run the [guest checks](BOOT-ACCEPTANCE.md) on a freshly built image,
including the separate Agent Desk icon, launch, persistence and undo. The
panels and wallpaper remain opt-in.

Upstream references: [Plasma console](https://develop.kde.org/docs/plasma/scripting/),
[scripting API](https://develop.kde.org/docs/plasma/scripting/api/),
[panel properties](https://github.com/KDE/plasma-workspace/blob/master/shell/scripting/panel.h),
[spacer behavior](https://github.com/KDE/plasma-workspace/blob/master/applets/panelspacer/main.qml),
[clock settings](https://github.com/KDE/plasma-workspace/blob/master/applets/digital-clock/main.xml)
and [task manager settings](https://github.com/KDE/plasma-desktop/blob/master/applets/taskmanager/main.xml).

## Dusk Horizon: glass and task-state indicators (opt-in)

Choose **Dusk Horizon** on the same **Plasma Style** page. It adds a
cool reflected edge to the floating dock, a darker translucent center for
icon legibility, and shape-coded indicators under native Task Manager items:
a short line for a running window, two dashes for minimized, a broad underline
on a lifted tile for active, and a double underline for attention. Hover
adds a quiet tint. Unopened pinned apps do not get a running indicator.
The marks use geometry as well as color; the style adds no animations and
does not modify font size, animation speed, or accessibility settings.

Only the translucent panel artwork is overridden. The theme asks Plasma to
use Dusk Glass for missing assets, including its opaque panel art. Keeping a
fully opaque panel is supported. Choose your prior Plasma Style to undo;
nothing automatically switches themes. This source option is not a new
installed-VM screenshot or part of any previously verified image.

The Task Manager states follow [KDE's native SVG element contract](https://develop.kde.org/docs/plasma/theme/theme-elements/#widgetstaskssvg).
