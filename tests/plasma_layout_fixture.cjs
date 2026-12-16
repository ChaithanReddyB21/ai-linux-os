// Exercise the real optional console script against a narrow in-memory host.
// This does not simulate KWin rendering or claim a Plasma boot.
'use strict';
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');
const source = readFileSync(join(__dirname, '..', 'desktop', 'plasma', 'layout.js'), 'utf8');
const plugins = ['kickoff', 'panelspacer', 'digitalclock', 'systemtray', 'icontasks']
    .map(name => 'org.kde.plasma.' + name);
const applications = ['org.kde.konsole.desktop', 'ai-linux-os-agent-desk.desktop',
    'ai-linux-os.desktop', 'org.kde.kate.desktop', 'systemsettings.desktop'];

function setup({width=1440, height=900, old=[], available=plugins, apps=applications,
                gridUnit=18, fail='', version='6.5.0'} = {}) {
    const active = old.slice();
    const messages = [];
    let nextId = 100;
    function Panel() {
        const self = this;
        self.id = nextId++;
        self.screen = 0;
        self.widgets = [];
        self.addWidget = type => {
            if (type === fail) return new Error('Widget unavailable');
            const widget = {type, settings: {}, writeConfig(k, value) {
                this.settings[this.currentConfigGroup[0] + '/' + k] = value;
            }};
            self.widgets.push(widget);
            return widget;
        };
        self.remove = () => active.splice(active.indexOf(self),1);
        active.push(self);
    }
    const globals = {applicationVersion:version, screenCount:2, gridUnit,
        knownWidgetTypes:available, panels:() => active.slice(), screenGeometry:() => ({width,height}),
        applicationExists:id => apps.includes(id), print:message => messages.push(message), Panel};
    function run(mode='preview') {
        messages.length = 0;
        const js = mode === 'preview' ? source : source.replace('})("preview");','})("apply");');
        vm.runInNewContext(js, globals, {timeout:2000});
        return JSON.parse(messages[0]);
    }
    return {active, run};
}
const other = Object.freeze({id:35, screen:1, location:'bottom'});
const upper = Object.freeze({id:36, screen:0, location:'top'});
const lower = Object.freeze({id:37, screen:0, location:'bottom'});
const side = Object.freeze({id:38, screen:0, location:'left'});
for (const old of [[],[other],[upper],[lower],[upper,lower]]) {
    const h=setup({old});
    const plan=h.run();
    assert.equal(plan.mode,'preview');
    assert.deepEqual(h.active,old);
    if (old.includes(upper)||old.includes(lower)) {
        assert.ok(plan.blockers.length);
        assert.throws(()=>h.run('apply'),/Occupied/);
        assert.deepEqual(h.active,old);
    }
}
for (const opts of [{available:plugins.slice(1)},{version:'5.27.0'},{width:600},{height:400}]) {
    const h=setup(opts);
    assert.throws(()=>h.run('apply'));
    assert.equal(h.active.length,0);
}
for (const fail of plugins) {
    const h=setup({old:[other,side],fail});
    assert.throws(()=>h.run('apply'),/Unable to add/);
    assert.deepEqual(h.active,[other,side]);
}
for (const width of [800,1024,1119,1120,1366,1920,3440]) {
    const h=setup({old:[other,side],width});
    const preview=h.run();
    const applied=h.run('apply');
    assert.equal(applied.mode,'apply');
    assert.deepEqual(applied,{...preview,mode:'apply'});
    assert.equal(h.active.length,4);
    const [bar,dock]=h.active.slice(2);
    assert.equal(bar.location,'top');
    assert.equal(bar.lengthMode,'fill');
    assert.equal(bar.floating,false);
    assert.equal(bar.height,28);
    assert.equal(bar.opacity,'adaptive');
    assert.equal(bar.hiding,'none');
    assert.deepEqual(bar.widgets[0].settings,{
        'General/menuLabel':'Dusk', 'General/icon':'ai-linux-os', 'General/applicationsDisplay':0
    });
    assert.deepEqual(bar.widgets[4].settings,{}); // Leave user tray controls to Plasma.
    assert.deepEqual(bar.widgets.map(x=>x.type),[plugins[0],plugins[1],plugins[2],plugins[1],plugins[3]]);
    for (const i of [1,3]) assert.equal(bar.widgets[i].settings['General/expanding'],true);
    assert.equal(bar.widgets[2].settings['Appearance/dateDisplayFormat'],1);
    assert.equal(bar.widgets[2].settings['Appearance/showSeconds'],0);
    assert.equal(bar.widgets[2].settings['Appearance/customDateFormat'],width<1120?'ddd d MMM  |':'dddd, MMM d  |');
    assert.equal(dock.location,'bottom');
    assert.equal(dock.lengthMode,'fit');
    assert.equal(dock.alignment,'center');
    assert.equal(dock.floating,true);
    assert.equal(dock.offset,0);
    assert.equal(dock.opacity,'translucent');
    assert.equal(dock.hiding,'none');
    assert.equal(dock.height,width<1120?46:56);
    assert.equal(dock.widgets.length,1);
    const settings = dock.widgets[0].settings;
    assert.equal(settings['General/iconSpacing'],width<1120?1:3);
    assert.equal(settings['General/fill'],undefined); // Use the only applet's full fit-content area.
    assert.equal(settings['General/maxStripes'],1);
    assert.equal(settings['General/groupingStrategy'],1);
    assert.equal(settings['General/showToolTips'],true);
    assert.equal(dock.widgets[0].type,plugins[4]);
    const pins=dock.widgets[0].settings['General/launchers'];
    assert.deepEqual(Array.from(pins),preview.bottom.pins);
    assert.ok(pins.includes('applications:ai-linux-os-agent-desk.desktop'));
    assert.ok(!pins.includes('applications:ai-linux-os.desktop'));
    assert.equal(pins.includes('applications:org.kde.kate.desktop'),width>=1120);
    assert.throws(()=>h.run('apply'),/Occupied/);
    assert.equal(h.active.length,4);
}
for (const apps of [[],['ai-linux-os.desktop']]) {
    const h=setup({apps,gridUnit:24}); h.run('apply');
    const [bar,dock]=h.active;
    assert.ok(bar.height >= 40 && dock.height >= 62);
    assert.equal(bar.widgets[0].settings['General/icon'],apps.length?'ai-linux-os':undefined);
    const pins=dock.widgets[0].settings['General/launchers'];
    assert.deepEqual(Array.from(pins),['preferred://filemanager','preferred://browser',...apps.map(x=>'applications:'+x)]);
}

// Short windows and large text may need less ornament, not fewer launchers.
// Pin policy remains width-based and must match the guest's live probe.
for (const [width,height,gridUnit,barHeight,dockHeight,spacing] of [
    [1280,659,18,28,46,1], [1280,660,18,28,56,3],
    [1319,900,24,40,62,1], [1320,900,24,40,76,3],
    [1440,900,0,28,56,3], [1120,540,14,28,44,1]
]) {
    const h=setup({width,height,gridUnit,apps:[...applications,'org.kde.discover.desktop']});
    const plan=h.run();
    assert.equal(h.active.length,0);
    h.run('apply');
    const [bar,dock]=h.active;
    assert.equal(bar.height,barHeight);
    assert.equal(dock.height,dockHeight);
    assert.equal(plan.top.height,bar.height);
    assert.equal(plan.top.date,bar.widgets[2].settings['Appearance/customDateFormat']);
    assert.equal(plan.top.launcher.icon,bar.widgets[0].settings['General/icon']);
    assert.equal(plan.bottom.height,dock.height);
    assert.equal(plan.bottom.iconSpacing,spacing);
    assert.equal(dock.widgets[0].settings['General/iconSpacing'],spacing);
    assert.deepEqual(plan.bottom.pins,[
        'preferred://filemanager','preferred://browser','applications:org.kde.konsole.desktop',
        'applications:ai-linux-os-agent-desk.desktop','applications:org.kde.kate.desktop',
        'applications:org.kde.discover.desktop','applications:systemsettings.desktop'
    ]);
}

// The action panel gets a fixed dock position only when its desktop ID exists.
const command = 'ai-linux-os-command-center.desktop';
for (const width of [800, 1024, 1440]) {
    const h = setup({width, apps: [...applications, command]});
    const expected = [
        'preferred://filemanager', 'preferred://browser', 'applications:' + command,
        'applications:org.kde.konsole.desktop', 'applications:ai-linux-os-agent-desk.desktop',
        ...(width >= 1120 ? ['applications:org.kde.kate.desktop'] : []),
        'applications:systemsettings.desktop',
    ];
    assert.deepEqual(h.run().bottom.pins, expected);
    assert.equal(h.active.length, 0);
    h.run('apply');
    assert.deepEqual(Array.from(h.active[1].widgets[0].settings['General/launchers']), expected);
}
for (const apps of [[command], ['ai-linux-os.desktop'], ['ai-linux-os-agent-desk.desktop']]) {
    const h = setup({apps});
    const plan = h.run();
    assert.equal(plan.top.launcher.icon, 'ai-linux-os');
    assert.equal(plan.bottom.pins[2], 'applications:' + apps[0]);
    assert.equal(plan.bottom.pins.length, 3);
}
