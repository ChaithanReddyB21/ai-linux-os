"""Dispatch the fixed installed timer command without loading the desktop."""
import sys


def run_quiet(state) -> int:
    try:
        from .timer_tick import _quiet_routine_tick
    except ImportError:
        print("BLOCKED ROUTINE_STORE", file=sys.stderr)
        return 1
    return _quiet_routine_tick(state)


def main() -> int:
    args = sys.argv[1:]
    # Only this exact unit argv shape gets the fast path. Other CLI requests
    # (including flags, relative paths, --help and errors) keep argparse.
    if (len(args) == 4 and args[0] == "--state-dir" and args[1].startswith("/")
            and args[2:] == ["run-due", "--quiet"]):
        from pathlib import Path
        return run_quiet(Path(args[1]))
    from .workbench import main as workbench_main
    return workbench_main()


if __name__ == "__main__":
    raise SystemExit(main())
