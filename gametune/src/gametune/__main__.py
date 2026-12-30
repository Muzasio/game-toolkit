"""Run the GUI, or print the checks with --check."""

import sys

from . import checks


def print_checks() -> int:
    for item in checks.all_checks():
        print(f"[{item.status:4}] {item.label}: {item.value}")
        if item.hint:
            print(f"       {item.hint}")
        if item.kept:
            print(f"       Kept after reboot: {item.kept}")
    apps = checks.background_apps()
    if apps:
        print("Background apps:")
        for name, kind, mib in apps:
            print(f"  {name} ({kind}): about {mib:.0f} MiB")
    return 0


def print_report() -> int:
    from . import recorder

    path = sys.argv[2] if len(sys.argv) > 2 else recorder.latest_log()
    if not path:
        print("No recording yet.")
        return 1
    print(recorder.report_text(recorder.analyze(path)))
    return 0


def lag(args: list[str]) -> int:
    """--lag [seconds]: watch the network, then print the report.
    --lag report [file]: print the last (or given) report. --lag stop: stop a running watch."""
    from . import lagwatch

    if args[:1] == ["stop"]:
        print("Stopped." if lagwatch.stop_running() else "No lag watch is running.")
        return 0
    if args[:1] == ["report"]:
        path = args[1] if len(args) > 1 else lagwatch.latest_log()
        if not path:
            print("No lag watch yet.")
            return 1
        print(lagwatch.report_text(lagwatch.analyze(path)))
        return 0
    try:
        seconds = float(args[0]) if args else None
    except ValueError:
        print("Usage: gametune --lag [seconds] | --lag report [file] | --lag stop")
        return 2
    print("Lag watch running. Play, then press Ctrl+C (or stop it in the window).")
    try:
        path = lagwatch.watch(seconds)
    except RuntimeError as exc:
        print(f"Failed: {exc}")
        return 1
    print()
    print(lagwatch.report_text(lagwatch.analyze(path)))
    return 0


def main() -> int:
    if sys.argv[1:2] == ["--lag"]:
        return lag(sys.argv[2:])
    if "--check" in sys.argv[1:]:
        return print_checks()
    if sys.argv[1:2] == ["--report"]:
        return print_report()
    from .gui import main as gui_main
    return gui_main()


if __name__ == "__main__":
    sys.exit(main())
