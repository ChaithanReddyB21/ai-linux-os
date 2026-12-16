// Dusk | Opt-in panel layout for KDE Plasma 6.
// Run unchanged in the Plasma desktop console for a read-only preview.
// In a disposable session with free top and bottom edges, change ONLY
// the final "preview" to "apply" to create both panels. See docs/PLASMA-LAYOUT.md.
(function (mode) {
    "use strict";
    if (mode !== "preview" && mode !== "apply") throw new Error("Unknown layout mode");
    if (typeof applicationVersion === "undefined" || !/^6\./.test(applicationVersion)) {
        throw new Error("Dusk requires KDE Plasma 6");
    }
    if (typeof screenCount === "undefined" || screenCount < 1) throw new Error("No screen");
    const screen = 0;
    const size = screenGeometry(screen);
    if (!size || !(size.width >= 800 && size.height >= 540)) {
        throw new Error("Use at least 800 x 540 logical pixels");
    }
    const unit = typeof gridUnit === "number" && gridUnit > 0 ? gridUnit : 18;
    const compact = size.width < 1120;
    // Slim chrome at standard scale. Honour larger system fonts, and give
    // small displays a shorter dock rather than shrinking labels to fit.
    const tight = compact || size.height < 660 || size.width < 55 * unit;
    const barHeight = 2 * Math.ceil(Math.max(14, unit - 4));
    const dockHeight = 2 * Math.ceil(Math.max(22, (tight ? 1.275 : 1.55) * unit));
    const date = tight ? "ddd d MMM  |" : "dddd, MMM d  |";
    const spacing = tight ? 1 : 3; // Plasma task manager: Normal / Large
    const types = {
        launcher: "org.kde.plasma.kickoff", gap: "org.kde.plasma.panelspacer",
        clock: "org.kde.plasma.digitalclock", tray: "org.kde.plasma.systemtray",
        tasks: "org.kde.plasma.icontasks"
    };
    const blockers = [];
    for (const key of Object.keys(types)) {
        if (knownWidgetTypes.indexOf(types[key]) === -1) blockers.push("Missing " + types[key]);
    }
    // Do not remove, resize, repurpose, or reconfigure anybody's panel.
    // Repeating an apply is harmless: the newly occupied edges block it.
    for (const existing of panels()) {
        if (existing.screen === screen || existing.screen < 0) {
            if (existing.location === "top" || existing.location === "bottom") {
                blockers.push("Occupied " + existing.location + " edge (panel " + existing.id + ")");
            }
        }
    }
    const pins = ["preferred://filemanager", "preferred://browser"];
    function pin(id) {
        if (!applicationExists(id)) return false;
        pins.push("applications:" + id);
        return true;
    }
    const hasCommandCenter = pin("ai-linux-os-command-center.desktop");
    pin("org.kde.konsole.desktop");
    const hasAgentDesk = pin("ai-linux-os-agent-desk.desktop");
    const hasDusk = hasCommandCenter || hasAgentDesk || pin("ai-linux-os.desktop");
    // The standalone console script also works outside a Dusk image. Leave
    // the distro icon untouched when neither installed launcher is present.
    const kickoff = {menuLabel: "Dusk", applicationsDisplay: 0};
    if (hasDusk) kickoff.icon = "ai-linux-os";
    if (!compact) {
        pin("org.kde.kate.desktop");
        pin("org.kde.discover.desktop");
    }
    pin("systemsettings.desktop");
    const plan = {
        mode: mode, screen: screen, width: size.width, height: size.height,
        top: {height: barHeight, launcher: kickoff, date: date,
              items: ["Launcher", "Flexible", "Clock", "Flexible", "Tray"]},
        bottom: {height: dockHeight, iconSpacing: spacing, pins: pins}, blockers: blockers
    };
    print(JSON.stringify(plan));
    if (mode === "preview") return;
    if (blockers.length) throw new Error("No panels added. " + blockers.join("; "));

    const created = [];
    function addPanel(edge, height, floating) {
        const panel = new Panel();
        if (!panel || !(panel.id >= 0)) throw new Error("Unable to create panel");
        created.push(panel);
        if (panel.screen !== screen) panel.screen = screen;
        panel.location = edge;
        panel.height = height;
        panel.alignment = "center";
        panel.offset = 0;
        panel.lengthMode = floating ? "fit" : "fill";
        panel.floating = floating;
        // The top follows the desktop/window contrast; the dock keeps
        // its translucent surface when a window meets the screen edge.
        panel.opacity = floating ? "translucent" : "adaptive";
        panel.hiding = "none";
        return panel;
    }
    function add(panel, plugin, group, config) {
        const widget = panel.addWidget(plugin);
        if (!widget || widget.type !== plugin) throw new Error("Unable to add " + plugin);
        if (group) {
            widget.currentConfigGroup = [group];
            for (const key of Object.keys(config)) widget.writeConfig(key, config[key]);
        }
    }
    try {
        const bar = addPanel("top", barHeight, false);
        add(bar, types.launcher, "General", kickoff);
        // Plasma's two expanding spacers compensate for the different widths
        // of the launcher and system tray as the tray contents change.
        add(bar, types.gap, "General", {expanding: true});
        add(bar, types.clock, "Appearance", {
            showDate: true, dateDisplayFormat: 1, dateFormat: "custom",
            customDateFormat: date,
            showSeconds: 0, showLocalTimezone: false
        });
        add(bar, types.gap, "General", {expanding: true});
        add(bar, types.tray);
        const dock = addPanel("bottom", dockHeight, true);
        add(dock, types.tasks, "General", {
            launchers: pins, iconSpacing: spacing,
            maxStripes: 1, groupingStrategy: 1, showToolTips: true
        });
        print("Dusk created top panel " + bar.id + " and dock " + dock.id + ".");
    } catch (error) {
        // Best effort: only undo objects made during this invocation.
        for (let i = created.length - 1; i >= 0; --i) {
            try { created[i].remove(); }
            catch (undoError) { print("Inspect new panel " + created[i].id + " in Edit Mode"); }
        }
        throw error;
    }
})("preview");
