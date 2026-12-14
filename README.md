# AI Linux OS

Early engineering checkout for a real Fedora Kinoite-derived Linux OS. See [GOAL.md](GOAL.md) for product requirements. The local Python command runs the Workbench host during development; it is not a bootable OS or an enabled visual agent.

## Open the Workbench on Windows

Double-click `Start-Workbench.cmd`. Its local state goes in the ignored `.state` folder.

## Optional Dusk desktop

[Dusk](docs/PLASMA-LAYOUT.md) adds a slim Plasma 6 top bar and a centered floating dock. Preview the layout before applying it in a disposable guest. The [Windward wallpaper](desktop/plasma/Dusk.png) is a separate choice. Neither is applied at login. Agent Desk opens a read-only Workbench status view, not a desktop-control session.

## Development

From the project folder with Python 3.12+:

    python -m unittest discover -s tests
    python -B -m aios --state-dir .state --open

The Workbench starts on a random loopback port and prints its URL. Stop with Ctrl+C. Set `--state-dir` to an explicit separate folder when testing. No provider keys or network connections are required for the local baseline.

Image recipes and boot evidence are separate from the local Workbench. Do not flash or install an unverified image on a primary PC. See the component documents in `docs/` for status and limits.

See the [product blueprint](docs/PRODUCT-BLUEPRINT.md) and [build checkpoint](docs/BUILD-STATUS.md).
