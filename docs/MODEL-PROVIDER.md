# One-shot cloud plans

The adapter in `aios/provider.py` is for a trusted local Python caller. It
does not enable an account, open a network listener, collect files, inspect the
desktop, read credentials, or run on Workbench startup. The Workbench has no
spending endpoint. This is a text planner, not a computer-use executor. There is
no configured account, sign-in UI, scheduled AI run or verified live response.

## Review and dispatch

1. Create `preview_plan(call_id, prompt)` with a fresh opaque ID per intended
   operation and only the selected task text (1–8192 UTF-8 bytes). Preview is
   local. Do not use the prompt, path or a person's name as the ID.
2. Show the person the account, destination, model, exact outbound JSON
   (`preview.body.decode("utf-8")`), time limit, total token bound and maximum
   price in microdollars. Render text safely; the preview contains private
   input. Display the actual provider's data terms before obtaining consent.
3. The trusted consent UI must retain the digest for the exact reviewed request
   only after approval. Bind it to the current user, account and ledger; reject
   account switches, cancellation and revoked grants. The digest detects drift,
   **not** identity or authorization. Never accept it as a bearer grant from
   an untrusted renderer or a model. The preview expires after 180 seconds.
4. Call `request_plan(ledger, preview, approved_digest=approved_digest, api_key=key)`
   once in a worker, using a key from the approved account's keyring. Never
   put the key in a URL, command line, logs, exported recipe or UI payload.
   The ledger must explicitly allow the API and have sufficient remaining
   requests, tokens and money. Use the same private ledger for all workers.
5. Render the returned `Plan.summary` and `Plan.steps` as **untrusted plain
   text**. No markup, commands, tools, links or actions are interpreted.
   A valid proposal proves neither factual correctness nor permission to act.

No credential storage, consent UI or keyring integration is provided here.
Never inject a transport from user data. The trusted transport interface
`(body: bytes, api_key: str, timeout: float) -> (status: int, body: bytes)`
exists so tests can exercise the adapter without a network connection.

## Bounds and recovery

Only one direct TLS POST to the Google Gemini Developer API is allowed, at
`https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent`.
No tools, redirect, proxy lookup, retries, second token-count call or fallback
model. The response limit is 64 KiB. Socket timeout is at most 20 seconds;
this is **not** a hard wall-clock guarantee for DNS or a slow stream. Late
proposals are discarded. A supervising worker must enforce cancellation and
a wall-clock deadline; it must not release an unknown reservation.

The token reservation deliberately uses the full published input limit
(1,048,576), plus 1,024 output tokens. That means a single call requires
**1,049,600 tokens and 263,680 microdollars ($0.263680)** available even for a
short prompt. This is a temporary hold, not an expected price. There is no
locally proven tighter tokenizer bound yet. For confirmed usage the adapter
calculates a standard-tier estimate at $0.25 per million uncached text input
tokens, $0.025 per million cached tokens, and $1.50 per million output tokens
including thinking. Cached tokens are a subset of input. These are not
invoices or account-wide limits. Check terms and rates again before enabling
real traffic. No assumption of a free plan, discounts or external credits.

- The [ledger](USAGE.md) claims the call before I/O. A timeout, HTTP failure,
  malformed envelope, unexpected model, inconsistent counts or missing
  metering leaves the full hold unknown. Inspect `ledger.pending()` and verify
  with provider records. Never automatically retry with a fresh ID.
- A valid receipt is reconciled **before** checking the proposed plan, even
  when output is refused, late, malformed, truncated or over budget.
- Stop on `ProviderError`, `BudgetError`, SQLite or filesystem errors.
  Inspect `ledger.receipt(call_id)` if reserved. Preserve the database if
  settlement failed. Never store the raw provider reply or dump local variables.

## Offline verification and provider references

Run `python -B -m unittest discover -s tests -p test_provider.py -v`. Tests
use temporary ledgers, synthetic text, mock transport and mocked HTTPS only.
A future opted-in integration check must confirm live schema acceptance,
model-version labels, account tier and observed token accounting before release.

- [Model and standard rates](https://ai.google.dev/gemini-api/docs/models/gemini-3.1-flash-lite)
- [REST structured response configuration](https://ai.google.dev/gemini-api/docs/generate-content/structured-output)
- [Response and usage metadata](https://ai.google.dev/api/generate-content)
- [Provider terms](https://ai.google.dev/gemini-api/terms)
