"""Count visible transcript text separately from recorded OS provider usage."""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from pathlib import Path

MAX_TEXT_BYTES = 4 * 1024 * 1024


def estimate_visible_text(text: str) -> dict:
    # A display heuristic, not a tokenizer or billing estimate.
    characters = len(text)
    return {
        "visible_characters": characters,
        "rough_visible_text_tokens": math.ceil(characters / 4),
        "method": "one token per four Unicode characters, rounded up",
        "exact_model_token_count": None,
    }


def read_text(path: Path | None) -> str:
    if path is None:
        data = sys.stdin.buffer.read(MAX_TEXT_BYTES + 1)
    else:
        with path.open("rb") as stream:
            data = stream.read(MAX_TEXT_BYTES + 1)
    if len(data) > MAX_TEXT_BYTES:
        raise ValueError("Use a UTF-8 text file no larger than 4 MiB")
    return data.decode("utf-8-sig")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--text", type=Path, help="A selected UTF-8 transcript or prompt")
    source.add_argument("--stdin", action="store_true", help="Read the selected text from stdin")
    parser.add_argument("--state-dir", type=Path,
                        help="Read the OS usage ledger from this existing Workbench state directory")
    args = parser.parse_args()
    report = {
        "dot_and_subagent_token_total": None,
        "dot_and_subagent_reason": "Model runtime telemetry is not exposed to this tool.",
        "visible_text_estimate": None,
        "os_recorded_provider_usage": None,
    }
    try:
        if args.stdin or args.text is not None:
            report["visible_text_estimate"] = estimate_visible_text(read_text(args.text))
        if args.state_dir is not None:
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
            from aios.usage import UsageLedger
            path = args.state_dir / "usage.sqlite3"
            if path.is_file():
                report["os_recorded_provider_usage"] = UsageLedger(path).summary()
            else:
                report["os_usage_state"] = "No provider ledger found in the selected state directory."
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        parser.exit(1, f"Count unavailable: {exc}\n")
    print(json.dumps(report, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
