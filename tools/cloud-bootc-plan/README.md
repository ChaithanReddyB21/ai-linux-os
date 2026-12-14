# Dusk manifest preflight, not a disk build

This branch-only check plans a QCOW2 **without** a user blueprint or a password.
It does not run osbuild, format a disk, attach loop devices, publish images,
or start a VM. A green result only demonstrates a planned graph, not applied
labels, signature verification, bootability, Fedora host support or VMware readiness.
The current host is not a qualified SELinux-enforcing Fedora release builder.

## Trigger and limits

Only a deliberate push to `cloud-bootc-plan` in this public, non-fork repository
by its named owner and triggering actor is eligible. No pull request, dispatch,
schedule, action dependency, workflow secrets, persisted checkout credential,
artifact or cache. Git fetch is anonymous. Pin the validator in the workflow
after review; commit both together (or add the workflow last). Source files
are checked out separately at reviewed commit
`8402d1ae1f0ea0ddd40c282299a609737cc2c3be`. A new source revision needs a
fresh review, pin and content tag. This does not rely on a previous job's store.

The only supported trial is a fresh standard GitHub-hosted Ubuntu 24.04 x64
VM. Time limit: 24 minutes. The runner must already have rootful Podman
with overlay at its default graph root. The local project guards require
12 GiB free there before the source image, 4 GiB before the builder pull,
and 1.5 GiB before planning, plus 256 MiB initially in runner temp. These
are conservative checks, not vendor minima or guarantees. The base was
about 6.9 GiB of decoded tar; builder layers total 601,627,798 compressed
bytes. No cleanup of installed tools, swapping of disks or paid fallback.

## Privilege boundary and evidence

Only the source OCI build runs the project recipe (including its lint);
it uses the pinned Kinoite 45 image. Upstream tests this containerized
manifest operation on Fedora bootc 44, **not** this 45 Kinoite + Ubuntu
combination. The official amd64 image-builder-cli digest and config ID
are pinned. The planner runs without networking, automatic pull or proxy
injection. Like upstream's smoke check, it temporarily uses rootful
`--privileged` and writable `/var/lib/containers/storage` so that inner
Podman can start, mount, inspect, and discard the local source container.
This is effectively root access to the disposable runner, not a read-only
security boundary. No checkout, host home, socket, credentials or output
directory is mounted. Do not use on a shared, self-hosted or personal machine.
Nested Podman/storage incompatibility, insufficient disk, throttling, or any
unknown schema must block the check, never prompt weaker security or retries.

Only fixed checkpoints are printed by the job script. The plan goes to a
private temporary file, not GitHub artifacts. The upstream disk graph can
include unselected sibling exports and a build-root remove-signatures option;
none are executed. The validator checks a narrow set of properties of a
trusted planner, not arbitrary manifest safety. Never reuse its JSON to
compose an image. Before real output, revalidate the actual private build
configuration, target image provenance and labeling on a suitable enforcing
builder, then check labels, enforcement and two independent guest boots.

For a local, unprivileged **fixture test only**, run
`python3 -I -B tools/cloud-bootc-plan/test_validate.py`. The sample is
synthetic and does not represent a produced manifest.

- [Official Linux amd64 builder](https://github.com/osbuild/image-builder-cli/pkgs/container/image-builder-cli)
- [Upstream invocation, defaults and Fedora test](https://github.com/osbuild/image-builder/blob/4b4f9e2cad717c0962854752d2e9b149b6ac9e41/test/_test_manifest.py#L194-L216)
- [Nested Podman resolver](https://github.com/osbuild/image-builder/blob/4b4f9e2cad717c0962854752d2e9b149b6ac9e41/pkg/bootc/resolver.go#L62-L168)
- [Planned mount labels](https://github.com/osbuild/image-builder/blob/4b4f9e2cad717c0962854752d2e9b149b6ac9e41/pkg/manifest/raw_bootc.go#L520-L548)
- [Other output pipelines](https://github.com/osbuild/image-builder/blob/4b4f9e2cad717c0962854752d2e9b149b6ac9e41/pkg/image/bootc_disk.go)
