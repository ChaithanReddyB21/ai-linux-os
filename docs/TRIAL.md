# Trial: selected-file copies

This local Python 3.12+ command stages only the files you select, shows their names, sizes and SHA-256 digests, then optionally creates a private task directory containing verified copies. It makes no model or network calls, opens no documents in apps, and never writes into an existing file. It is not a VM, a restore point, a document editor, a visual diff or a persistent undo service. It does not expose an HTTP endpoint.

## Try it

From the checkout with **two existing, trusted local directories**: choose the source project and the parent for new outputs. The following examples assume the named documents already exist. Substitute paths you have selected. The preview reads the selected files but creates no output.

    python -B -m aios.trial "/home/me/project" "/home/me/review" notes.txt "draft/report.pdf"

Add `--interactive` to preview and optionally apply in the **same run**:

    python -B -m aios.trial --interactive "/home/me/project" "/home/me/review" notes.txt "draft/report.pdf"

PowerShell equivalent:

    python -B -m aios.trial --interactive 'D:\Project' 'D:\Review' 'notes.txt' 'draft\report.pdf'

1. Check both absolute paths, the new `task_dir`, byte count and each selected relative path in the JSON. No siblings or directory contents are inferred. To change the selection, cancel and preview again.
2. Enter the **exact task_id** shown during that run to apply. Anything else cancels. Each preview creates a new ID. If any selected source changed, preview again; the old authorization cannot be reused.
3. Inspect the copies while the prompt remains open. Enter `UNDO` to remove unchanged copies, or press Enter to keep them. **Exiting discards the receipt; reopening the command cannot undo a previous task.** Never point a cleanup tool at a directory based on a JSON receipt alone.

No existing folder is adopted as a task folder. Every file is created exclusively under `<output_root>/trial-<random>/<selected path>`. Only the regular file's main data bytes are copied, not metadata, extended attributes, alternate streams, permissions or executable bits. **Treat copies as untrusted**: this does not preserve platform quarantine markings. Do not open untrusted programs or active content on the host.

## Integration contract

    from aios.trial import Trial, TrialError

    task = Trial(input_root, output_root, ["notes.txt", "draft/report.pdf"])
    manifest = task.preview()             # detached JSON-compatible dict
    # Only after the trusted UI confirms this task and this exact manifest:
    receipt = task.apply(approved=True)
    # Only after a second explicit decision, in the same process:
    report = task.undo(approved=True)

- Keep the live `Trial` object in trusted host memory. Neither the model nor a remote client chooses roots, invokes methods, supplies a receipt for deletion, or decides approval. The boolean is a caller contract, not an authentication mechanism. The terminal confirmation is for a trusted local user.
- Preview returns `task_id`, `operation` (always `copy`), `state`, `input_root`, `output_root`, `task_dir`, `total_bytes`, and `files` containing `path`, `bytes`, `sha256`. Approval applies the complete reviewed selection, never a client-edited manifest. Do not send local paths, digests or filenames to a provider.
- Apply returns the verified `created` relative paths, task ID, state and destination. Calls without literal `True`, invalid transitions and failed validations raise `TrialError`, a `ValueError`. The same task cannot be applied twice.
- A failed write may leave a **partial** directory. This is not an atomic batch. Never report partial work as successful. When `task.preview()["state"] == "partial"`, the live object still accepts an explicitly approved undo of verified outputs. Unverified paths, including any incompletely written file, are never deleted automatically.
- Undo returns `removed`, `missing`, `conflicts`, and `retained_dirs`. It compares parent identity, file identity, metadata, size and SHA-256. New or edited files, replacements, aliases and unverified paths are left for review. Only tracked, empty task directories are eligible for removal. Undo is single-use; any remaining conflict is a manual decision. A missing path is reported separately, not counted as removed.

## Bounds and release gates

- Up to 128 files, 32 MiB **combined staged content** and 64 relative path components per file. Verification also uses temporary read buffers. This is a per-task cap, not a process-wide memory guarantee. A future broker must bound concurrent previews, expire pending requests and account for transient buffers.
- No recursive discovery or shell expansion inside this module. Use quoted literal paths; shells can expand globs **before** invocation. Reject absolute selections, parent traversal, reserved names, case/normalization collisions, links, reparse points, non-regular files and multiple hard links. Windows rejects UNC and mapped network drives. On Linux, use a trusted local mount: a path alone cannot certify storage locality or identify every bind mount.
- Linux walks no-follow directory descriptors. Windows checks each component, including junctions, and verifies file identities. This code does **not** provide a hostile-process boundary: the final check and unlink are separate operations, and Windows path lookup is not descriptor-relative. Do not share writable output folders with untrusted processes or agents. Guard concurrent publication with an exclusive host-side broker before production use.
- There is no persistent journal, crash recovery, guest transfer, UI approval binding, quarantine policy or direct-to-original merge yet. A future version should atomically publish verified copies, bind approval to an immutable manifest, preserve origin markings, and verify cross-restart conflict handling before accepting guest outputs.

## Checks

    python -B -m unittest discover -s tests -p test_trial.py -v

Every write in the tests uses disposable temporary folders. The suite covers CLI dry-run and interactive decisions, exact binary copies, altered previews and sources, path and size guards, hard links, existing files and folders, partial failure, task isolation, replacement with identical content, and folder substitution. Windows exercises real junctions; Linux additionally exercises a leaf symlink and FIFO. Run the Linux suite on the target filesystem before promotion.
