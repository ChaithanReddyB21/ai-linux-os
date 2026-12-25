# Check the native payload before a private image build

The Containerfile and the standalone layer exporter can drift independently. Run
this check in the checkout being packaged, with a fresh private output path:

    python3 -B os/export_layer.py /private/fresh/app.tar
    python3 -IB tools/check_native_payload.py --layer /private/fresh/app.tar

The verifier derives the intended *files* from the source checked by
`os/build.py` and the Containerfile COPY instructions. It compares each tar
member's path, bytes, type, owner and permissions, including BUILD-INFO.json.
It does not extract members. Additional, missing, duplicated or linked files
and new ambiguous COPY dialects fail. Directories present must be ancestors of
the expected files. This checks source-to-layer consistency, not source origin,
OCI layer order, package signatures, the whole disk, or GUI behavior.

For an independently prepared trusted, read-only tree of the exact base, add
`--base-root /private/offline-fedora`. The checker resolves executable paths
inside that tree, including image-absolute symlinks, without executing guest
code. It checks static file type, size and executable bits; dependency
libraries, effective ACLs and access inside a graphical session are not tested.
The check does not mount, pull, install or copy a base. Never pass the live host
or a tree that another process is changing.

Quick Add explicitly uses `/usr/bin/kdialog` both for KDE menu visibility and
for its input dialog. The image recipe now checks that executable even when the
desktop-entry syntax validator passes. A KDE style chooser is optional; if the
candidate promises one, pass `--require-style` together with the base root. It
requires either `/usr/bin/systemsettings` or `/usr/bin/kcmshell6` independently
of KDialog. This does not show that the Plasma Style KCM is installed, nor that
the chooser opens. Only a booted desktop action test answers that.
