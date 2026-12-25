import configparser
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest


class LayerTest(unittest.TestCase):
    def test_deterministic_layer_with_valid_mode_and_no_overwrite(self):
        script = Path(__file__).resolve().parents[1] / "os" / "export_layer.py"
        with tempfile.TemporaryDirectory() as scratch:
            first, second = (Path(scratch) / f"app{n}.tar" for n in (1, 2))
            def build(path):
                return subprocess.run([sys.executable, "-B", str(script), str(path)],
                                      capture_output=True, text=True, timeout=15, check=False)
            r1 = build(first)
            r2 = build(second)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            state = json.loads(r1.stdout)
            self.assertEqual(state["kind"], "application-layer")
            self.assertFalse(state["boot_verified"])
            self.assertEqual(first.read_bytes(), second.read_bytes())
            self.assertEqual(state["sha256"], hashlib.sha256(first.read_bytes()).hexdigest())
            self.assertNotEqual(build(first).returncode, 0)
            with tarfile.open(first, "r:") as layer:
                self.assertEqual(layer.getmember("usr/bin/ai-linux-os").mode, 0o755)
                self.assertTrue(layer.getmember("usr/lib/ai-linux-os/aios/provider.py").isfile())
                self.check_dusk_assets(layer)
                self.assertTrue(all(not m.name.startswith("/") and ".." not in m.name.split("/")
                                    for m in layer.getmembers()))

    def check_dusk_assets(self, layer):
        """The Podman recipe and direct tar export install the same opt-in files."""
        root = Path(__file__).resolve().parents[1]
        recipe = (root / "os/Containerfile").read_text().splitlines()
        manifest = json.load(layer.extractfile("usr/lib/ai-linux-os/BUILD-INFO.json"))
        units = {f"desktop/systemd/dusk-routine.{suffix}":
                 f"usr/lib/systemd/user/dusk-routine.{suffix}" for suffix in ("service", "timer")}
        expected = {
            **units,
            **{f"desktop/plasma/dusk-horizon/{name}": f"usr/share/plasma/desktoptheme/dusk-horizon/{name}"
               for name in ("metadata.json", "plasmarc", "colors", "widgets/tasks.svg",
                            "translucent/widgets/panel-background.svg")},
            **{f"desktop/plasma/dusk-glass/{name}": f"usr/share/plasma/desktoptheme/dusk-glass/{name}"
               for name in ("metadata.json", "plasmarc", "colors", "widgets/panel-background.svg",
                            "translucent/widgets/panel-background.svg",
                            "solid/widgets/panel-background.svg", "opaque/widgets/panel-background.svg")},
            "desktop/plasma/ai-linux-os-agent-desk.desktop": "usr/share/applications/ai-linux-os-agent-desk.desktop",
            "desktop/plasma/ai-linux-os-add-today.desktop": "usr/share/applications/ai-linux-os-add-today.desktop",
            "desktop/plasma/ai-linux-os-add-today.py": "usr/libexec/ai-linux-os-add-today.py",
            "desktop/plasma/layout.js": "usr/share/ai-linux-os/dusk/layout.js",
            "desktop/plasma/Dusk.png": "usr/share/ai-linux-os/dusk/Dusk.png",
        }
        self.assertEqual({line for line in recipe if line.startswith("COPY desktop/")},
                         {f"COPY {src} /{dst}" for src, dst in expected.items()})
        for folder in ("usr/share/ai-linux-os", "usr/share/ai-linux-os/dusk"):
            self.assertTrue(layer.getmember(folder).isdir())
            self.assertEqual(layer.getmember(folder).mode, 0o755)
        theme = "usr/share/plasma/desktoptheme/dusk-glass"
        for suffix in ("", "/widgets", "/translucent", "/translucent/widgets", "/opaque",
                       "/opaque/widgets", "/solid", "/solid/widgets"):
            folder = layer.getmember(theme + suffix)
            self.assertTrue(folder.isdir())
            self.assertEqual((folder.uid, folder.gid, folder.mode), (0, 0, 0o755))
        for src, dst in expected.items():
            item = layer.getmember(dst)
            self.assertTrue(item.isfile())
            self.assertEqual((item.uid, item.gid, item.mode), (0, 0, 0o644))
            data = layer.extractfile(item).read()
            self.assertEqual(hashlib.sha256(data).hexdigest(), manifest["sources"][src])
            if src.endswith(".png"):
                self.assertEqual(data, (root / src).read_bytes())
            else:
                self.assertEqual(data, (root / src).read_text(encoding="utf-8-sig").encode())
        share_files = {m.name for m in layer if m.isfile() and m.name.startswith("usr/share/")}
        self.assertSetEqual(share_files, {p for p in expected.values() if p.startswith("usr/share/")} | {
            "usr/share/applications/ai-linux-os.desktop",
            "usr/share/icons/hicolor/scalable/apps/ai-linux-os.svg",
        })
        self.assertTrue(all(m.name.startswith("usr/") for m in layer))
        self.assertSetEqual({m.name for m in layer if m.name.startswith("usr/lib/systemd/")},
                            set(units.values()))  # no presets, enablement links, or system units
        icon = "/usr/share/icons/hicolor/scalable/apps/ai-linux-os.svg"
        self.assertIn(f"COPY payload/ui/mark.svg {icon}", recipe)
        self.assertEqual(layer.extractfile(icon[1:]).read(),
                         layer.extractfile("usr/lib/ai-linux-os/ui/mark.svg").read())
        for name, groups in (("ai-linux-os", ("Desktop Entry", "Desktop Action AgentDesk")),
                             ("ai-linux-os-agent-desk", ("Desktop Entry",)),
                             ("ai-linux-os-add-today", ("Desktop Entry",))):
            entry = configparser.ConfigParser(interpolation=None)
            entry.read_string(layer.extractfile(f"usr/share/applications/{name}.desktop").read().decode())
            for group in groups:
                self.assertEqual(entry[group]["Icon"], icon)
