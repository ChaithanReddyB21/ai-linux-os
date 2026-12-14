# Verify a private Dusk disk download

This offline tool checks **the exact bytes of one disk file**. It does not
download, encrypt, decrypt, upload, publish, mount, install or boot anything.
A passing result does not prove that a real image exists, that it was delivered
privately, that its contents are safe, or that it boots in QEMU or VMware.

## Before starting

- Keep the build, manifest, parts, recovered disk and any decryption material
  in owner-controlled, private storage. Use separate local directories outside
  the checkout and outside shared or synced folders. Public source code does
  **not** authorize a public binary, workflow artifact or screenshot.
- Obtain the expected lowercase SHA-256 of the **exact manifest file** from
  an independently authenticated build receipt for the intended version,
  or verify a signed digest with an already trusted key separately. This tool
  compares the digest; it does not verify signatures. Do not use a hash from
  the same untrusted bundle or compute a replacement pin after a mismatch.
- If a private transfer used compression or encryption, authenticate and undo
  it first. Keep only the raw parts and manifest in the parts directory. Use
  a private, existing, separate destination with enough space for the whole
  disk; prefer local NTFS on Windows. Keep both directories and their parents
  under your control, with no concurrent changes. File permissions on Windows
  inherit the folder's ACLs. Avoid symlinks, junctions and cloud placeholders.

## Run

From the repository root with Python 3.12 or later, substitute the trusted
64-character digest. On Windows PowerShell:

    py -3.12 -I -B tools\verify_download.py "D:\Private\Parts" "D:\Private\Output" --manifest-sha256 "YOUR_TRUSTED_SHA256"

On Linux:

    python3 -I -B tools/verify_download.py ~/private/parts ~/private/output --manifest-sha256 "YOUR_TRUSTED_SHA256"

Exit code 0 means each part matched its declared size and SHA-256, and the
assembled file was flushed to disk and read back to check its size and SHA-256.
The final file appears only after verification. Windows uses no-replace rename;
POSIX requires hard links in the output directory. Existing destinations are
never replaced. An ordinary verification failure removes temporary output;
after forced termination, an incomplete `.dusk-*.partial` file may remain.
Never boot a partial file. Recheck the trusted receipt and replace only the
bad or missing parts from the approved private source. No network is used.

## Manifest contract for the build

The file `Dusk.parts.json` is a UTF-8 JSON object without a BOM, at most 1 MiB.
Hash its original bytes including whitespace and any final newline. The schema
is strict: no unknown fields, duplicate keys, paths, or alternate names.
A build must populate the whole-file size and SHA-256 from its verified,
powered-off standalone disk **before splitting**. Do not substitute the hash
of a source QCOW2 for a converted VMDK or use a previous build's digest.
Use the actual raw part sizes and hashes in their original order. Keep the
manifest digest and build identity together in the independently trusted receipt.

- `schema`: `dusk-disk-parts-v1`.
- `file`: exactly `Dusk.qcow2` or `Dusk.vmdk`.
- `bytes`: positive integer file length, not virtual capacity; maximum 1 TiB.
- `sha256`: 64 lowercase hex digits from the full disk's build checksum.
- `parts`: 1–999 objects, each containing only `name`, `bytes` and `sha256`.
  Names are sequential from `Dusk.part001`. Part lengths are positive integers
  no larger than 1,800 MiB (1,887,436,800 bytes) and must sum to the full size.
  Digests cover raw part bytes. Extra entries in the input directory are rejected.

Run the synthetic tests with:

    python -B -m unittest discover -s tests -p test_verify_download.py -v

The tests generate temporary bytes, not an operating system or a VM. Native
Windows behavior and target hypervisors require independent checks.
