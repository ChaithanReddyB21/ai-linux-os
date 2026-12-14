# Usage and spending limits

The Workbench reads `usage.sqlite3` under its private state directory. The
default is **API off**, with zero monetary and token allowances. Inspecting a
fresh ledger does not create a file. This module never contacts a provider,
reads a key, or stores prompts, responses or files. A local task without an API
call costs no API tokens; do not fabricate a provider receipt for it.

## What the counters mean

- **Spent**: settled calls only. A provider-reported all-in charge takes
  precedence. Otherwise the ledger calculates a cost from the frozen rates
  and confirmed token counts. A calculated cost is not an invoice.
- **Held**: the entire allowance for calls not yet dispatched or whose outcome
  is unknown. An interrupted call never becomes free just because time passed.
- **Remaining**: limit minus spent minus held, floored at zero. The separate
  overage fields show a deficit, including outstanding holds. A late higher
  charge is recorded, not clipped. Further calls block when their allowance
  cannot fit.
- **Units**: integer USD microdollars (1,000,000 = USD 1). Prices are
  microdollars per million tokens. Combine input and output charges before
  rounding up once per call; add fixed tool charges in microdollars. Example
  fixture: an input rate of 1,000,000 and output rate of 2,000,000 correspond
  to USD 1 and USD 2 per million respectively, not current provider prices.
- **Scope**: one cumulative envelope per database; no automatic reset. All
  clients must use the same trusted policy and file. Limits are constructor
  arguments, not persisted user preferences. Request limit defaults to 100,
  counting reserved, unknown and settled calls. API enablement, token and
  money limits are separate gates. This is not an account-wide provider cap.

## Adapter contract

Use Python 3.12+ with SQLite 3.37+ (STRICT tables). Keep the database on a
local filesystem in an owner-only directory. Use a new opaque ID per intended
provider operation. Do not use prompts, filenames, credentials, URLs or
personal information as identifiers. Only the trusted adapter may authorize
a dispatch. The Workbench exposes an aggregate view, not a spending endpoint.

```python
from aios.usage import UsageLedger

# State projection, safe with the API disabled.
ledger = UsageLedger(state_dir / "usage.sqlite3")
usage = ledger.summary()
held_calls = ledger.pending()
```

A future adapter must check the user's grant, routing, approved payload and
deadline independently. The following sequence contains no provider I/O.
The numbers are synthetic test fixtures for a separate temporary file.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from aios.usage import UsageLedger

with TemporaryDirectory() as temp:
    ledger = UsageLedger(Path(temp) / "test.sqlite3", api_enabled=True,
                         token_limit=100, budget_micros=200, request_limit=3)
    cost = ledger.reserve("call-1", input_tokens=10, max_output_tokens=20,
                          input_micros_per_million=1_000_000,
                          output_micros_per_million=2_000_000,
                          provider="fixture", model="sample",
                          task_id="task-1", run_id="run-1")
    assert cost == 50
    ledger.begin_dispatch("call-1")
    assert ledger.summary()["unknown_calls"] == 1
    # Synthetic metering only: if real totals were unknown, stop here.
    cost = ledger.reconcile("call-1", input_tokens=8, output_tokens=6)
    assert cost == 20
    assert ledger.receipt("call-1")["reported_micros"] is None
```

1. **Reserve** with a conservative bound on all billable input and the maximum
   output, not an average estimate. Optional `max_tool_micros` covers tools.
   `BEGIN IMMEDIATE` serializes checking and committing the hold. Unpriced
   input/output is rejected. Do not dispatch if worst-case cost is unknown.
2. **Claim once** with `begin_dispatch(call_id)` immediately before I/O. It
   changes reserved to unknown durably before returning, so a crash at any
   point cannot authorize another attempt. No ledger transaction spans I/O.
   Only `cancel(call_id)` before dispatch releases an unused reservation.
3. **Timeout or missing usage**: leave unknown. `mark_unknown(call_id)` is
   idempotent for an unknown call; it never grants a retry. Reopen the file,
   inspect `pending()`, and verify provider records before settling. No
   automatic expiry, retry, alternate provider or budget reset.
4. **Settle once** with confirmed input and output counts. Optional fields:
   `cached_input_tokens` is a subset of input, not extra tokens;
   `cache_micros_per_million` supplied at reservation may discount them.
   Otherwise charge at the regular rate. `reported_micros` is the all-in
   total, never added to `tool_micros`. A reserved tool cost requires either
   confirmed tool cost (possibly zero) or an all-in reported amount. Preserve
   `latency_ms` when known. A repeated identical settlement is harmless;
   conflicting settlements fail. Use zero counts for a dispatched operation
   only with confirmed zero usage. Reconciliation remains possible with API
   access disabled.
5. **On a ledger error**, stop before I/O. Never replace a locked or invalid
   database with an empty ledger. `BudgetError` denotes invalid input,
   a denied policy or a state conflict. Storage failures surface as
   `sqlite3.Error` or `OSError`.

`summary()` returns JSON-safe spent/held/remaining amounts and tokens, input
and output counts, request counters and `reported_calls`. `receipt(call_id)`
retains the original bounds, frozen rates, optional public model and opaque
task/run labels, `computed_micros`, `reported_micros` and `spent_micros`.
Absent metering is null, not a claim of zero usage. Multi-tier pricing,
provider-side lookups, account synchronization, live timeouts and durable
policy management are not implemented here.

## Verify offline

From the checkout, run:

```text
python -B -m unittest discover -s tests -p test_usage.py -v
```

Tests use temporary databases. They include six competing clients, duplicate
dispatch prevention, restart with unknown charges, spending overruns, a
denied first request, malformed input and a corrupt ledger.
