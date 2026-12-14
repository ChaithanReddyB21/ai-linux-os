# Trial receipts: evidence after restart

An optional, local host API records an already applied copy trial. After the
process exits, a new process can check whether the recorded copies still match.
It cannot resume the task, approve a change, delete a file or recover an
interrupted copy. The separate [Trial CLI](TRIAL.md) still has live-only undo
and does not automatically save receipts.

## Host contract

A trusted host, not a model or guest, supplies:

- An already approved destination root and the exact task ID from its own task
  record. Never infer either from a receipt, a directory listing or a model.
- A pre-existing private local receipt directory, separate from the output tree
  and outside the input tree. Use a directory owned by the running user with
  mode 0700 on Linux. On Windows the host must provision a private ACL first.
- A dedicated 32-byte random secret kept separately by the host across restarts,
  for example in a local credential store. Do not derive it from the task ID,
  hardcode it, log it or place it beside the receipts. This library neither
  generates a fallback key nor configures a credential store.

After the trusted UI approves the exact selection and a live
`task.apply(approved=True)` succeeds, persist evidence explicitly:

```python
from aios.trial_receipts import ReceiptError, stage_receipt, verify_receipt

record = stage_receipt(task, private_store,
                       approved_output_root=review_root, key=host_key)
# record: {"task_id": "...", "state": "recorded", "file_count": 2}

# Later, even in another process, reload the trusted scope and key independently.
try:
    report = verify_receipt(known_task_id, private_store,
                            approved_output_root=review_root, key=host_key)
except ReceiptError:
    status = "unavailable"
else:
    status = report["state"]  # "verified" or "conflict"
```

- **Recorded**: the live applied task and its outputs matched at staging. A
  second stage never overwrites a receipt. Staging errors raise `ReceiptError`;
  an applied copy can still exist without a saved record. Do not apply again.
- **Verified**: at inspection, the selected files and task directory structure
  matched. This is not proof the content is safe, an approval, or an atomic
  filesystem snapshot. The count is the number originally recorded, not a
  count of surviving files.
- **Conflict**: the authenticated set could not be confirmed in full, including
  missing, changed, unreadable, additional or substituted entries. No cleanup
  is attempted. Unexpected children are compared by name only, never opened.
- **Unavailable**: a missing key, changed scope, inaccessible journal,
  malformed data, invalid signature or unsafe receipt blocks verification.
  Require a local review. Never use a receipt for deletion, even when verified.

## Evidence and limits

The versioned HMAC-SHA256 context binds platform, host-supplied task ID,
destination path and filesystem identity, and private-store identity. Authentication
precedes JSON parsing. The reader also enforces canonical JSON, strict fields,
the Trial selection rules, the 1 MiB receipt bound and the 32 MiB aggregate
copy limit. Directory identities, single-link file metadata and SHA-256 content
are rechecked. The record carries selected **relative names and digests in
plaintext**, not source paths, file bodies, unrelated directory names or the
key. Keep it private. Reports return only task ID, state and file count.
Do not upload raw receipts or local exception traces.

The store uses exclusive file creation, file sync, directory sync on POSIX
and read-back. A crash can leave a partial receipt: verification rejects it
rather than guessing or silently replacing it. This is not a transactional
copy journal or protection against rollback. A filesystem identity change
after remount can invalidate an otherwise intact record. Use trusted, stable
local directories and serialize writers. Like Trial, Windows path checks are
not a hostile concurrent-process boundary; use a separate broker for isolation.
Production integration still needs host key lifecycle, task history, retention,
recovery and testing on the target Linux filesystem.

## Disposable tests

```text
python -B -m unittest discover -s tests -p test_trial_receipts.py -v
```

The restart case launches a fresh interpreter after moving the source out of
the way. Other cases cover changed and partial copies, extra children, identity
replacement, links and Windows junctions, authentication, malformed payloads,
wrong scopes, missing keys, write-once behavior and POSIX directory permissions.
