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


def main() -> int:
    if "--check" in sys.argv[1:]:
        return print_checks()
    if sys.argv[1:2] == ["--report"]:
        return print_report()
    from .gui import main as gui_main
    return gui_main()


if __name__ == "__main__":
    sys.exit(main())
