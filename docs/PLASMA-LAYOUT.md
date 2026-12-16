# Dusk: optional Plasma 6 panels

Dusk is a native Plasma panel script, not a desktop simulation. Its default
mode prints a plan and makes **no panel changes**. Nothing installs it at login.
It does not change wallpaper, theme, keyboard shortcuts, or the user's existing
panel configuration. Plasma panels apply across activities.

- **Top:** a full-width slim panel with a branded Dusk launcher, a clock flanked by two
  expanding spacers, and the system tray. Plasma's spacers compensate for
  unequal edge contents; no hard-coded left offset. The clock uses local time
  with the date beside it and no seconds. Tight screens get a shorter date and more room for the tray.
- **Bottom:** an always-visible, centered, content-sized floating icon task
  manager. It uses one row, groups windows by app, and gives icons more room on wide screens. Preferred files and browser launchers remain available without AI.
  Additional pins depend on installed applications; the Agent Desk shortcut
  falls back to Workbench and is omitted if neither is installed.
- **Appearance:** heights scale with Plasma's grid unit. Panel translucency is
  a request to the selected theme, not a forced blur. No wallpaper, additional
  processes, animations, polling, or web assets are introduced by the layout.

## Try the Dusk Night shell style

On a build that includes Dusk Night, open **System Settings → Plasma Style**
and choose **Dusk Night**. This is a native Plasma style, not a Global Theme:
the indigo surfaces and lilac selection colors do not reset your panels,
wallpaper, shortcuts, or application theme. It uses Plasma's built-in
artwork as a fallback and requests no background blur. Switch to the
previous Plasma Style to undo. Before using it as a default, verify the
actual tray, launcher, clock and dock contrast over the wallpaper in a VM.

## Try Dusk Glass instead (optional)

Choose **Dusk Glass** under **System Settings → Plasma Style** when available.
The style requests KDE's native blur behind panels. It does not turn desktop
effects on globally, and it does not change the existing panel layout or
wallpaper. It includes darker solid panel artwork for contexts where the
glass effect is unavailable or the panel is set to opaque. Use **Dusk Night**
to return to a style that does not request blur.

The compact Command Center is a Firefox view. It uses static glass styling
inside the page without live filters. It never shows the wallpaper or nearby
windows through the browser. Native Plasma panel blur is separate.

To check the Plasma style on a machine that already supports effects, compare
the same panel and wallpaper region with the panel set to opaque and with
translucency allowed. Use a fixture wallpaper with light and dark detail so
you can tell blurred content from a plain tint. Also check an unsupported
or effects-off session: the panels should remain solid and readable. The
style being selected, or the compositor advertising blur, is not proof that
the hardware is rendering it. Restore the previous style and opacity
setting afterward.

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

## Open the compact Command Center

Choose **Dusk Command Center** in the app menu or, after applying this
optional layout, select its checklist icon in the dock. The layout pins it
only if the command-center launcher is installed. The entry opens a compact
Workbench view on loopback; no AI provider or sign-in is required. Use the
full Workbench for the rest of your settings and history.

The launcher opens a Firefox window with a 15-minute idle timeout. **Full
view** opens more Workbench controls in that same short-lived session. For
reminder delivery, open the regular **AI Linux OS Workbench** application
or use the separately opted-in scheduler. The compact launcher is not a
Plasma drawer or an Agent Desk control session.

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
