# AI Linux OS goal

Build a real, installable daily-driver Linux PC operating system with a complete native desktop and an assistant that works in its own local workspace while the owner keeps using the PC. The owner's mouse, keyboard, windows and files remain under their control. Build the bootable Linux image and concurrent assistant in parallel.

## Non-negotiables
- A normal desktop, files, apps, updates, recovery, accessibility and manual controls work without an AI account.
- On-demand visual agent workspace with defined inputs, visible progress, stop and human takeover, no host focus theft.
- Daily briefs, scheduled local routines, safe output review, and honest token and cost accounting.
- Cloud API planning behind local grants and a provider boundary. No unrestricted shell, ambient screen collection, unapproved external write or silent cloud fallback.
- Low idle CPU/RAM, power-aware work, and compatibility claims limited to tested hardware. Measure against stock Kinoite. A complete product is the goal, not a demo.
- No repartitioning, changes to the Windows installation, personal credentials, or public release of unverified images as part of the first build.

Product and engineering blueprint: [docs/PRODUCT-BLUEPRINT.md](docs/PRODUCT-BLUEPRINT.md)

## Promotion
Foundation tests on this checkout -> Linux image build -> verified boot and app launch in an isolated VM -> spare-disk testing -> stable only after recovery and hardware validation. Never use the Windows drive as a test target.
