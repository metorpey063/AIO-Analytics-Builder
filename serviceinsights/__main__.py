"""Service Insights engine.

    python3 -m serviceinsights mappings --alias <sf alias> --out <dir>   # maintainer, read-only: CRM -> DMO mappings
    python3 -m serviceinsights capture --from <dir>     # maintainer: Package & Deploy exports -> package/
    python3 -m serviceinsights snapshot demos/<slug>   # maintainer, read-only: the seeded org's DMOs -> package/data
    python3 -m serviceinsights check|deploy|status|reset --profile <key>   # CSV-backed Service Insights in any org
    python3 -m serviceinsights seed demos/<slug> facts|plan|apply|refresh|verify|reset|remove|flows-restore
                                                        # real service history in an org (see seed.py)

Commands never prompt; they exit non-zero with a clear message on failure.
"""

import os
import sys


def _arg(argv, flag, default=None):
    return argv[argv.index(flag) + 1] if flag in argv and argv.index(flag) + 1 < len(argv) else default


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        sys.exit(__doc__)
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    cmd = argv[0]
    if cmd == "capture":
        from serviceinsights import capture
        src = _arg(argv, "--from") or sys.exit("capture needs --from <dir with the 3 dashboard package exports>")
        capture.capture(src)
    elif cmd == "mappings":
        import json
        from serviceinsights import capture
        alias = _arg(argv, "--alias") or sys.exit("mappings needs --alias <sf CLI alias of the source org>")
        out = _arg(argv, "--out") or sys.exit("mappings needs --out <dir with the package exports>")
        contract = json.load(open(os.path.join(capture.PKG_DIR, "data_contract.json")))
        capture.fetch_mappings(alias, out, [t["dmo"] for t in contract.values()])
    elif cmd in ("check", "deploy", "status", "reset"):
        from serviceinsights import deploy
        deploy.run(cmd, _arg(argv, "--profile") or sys.exit(f"{cmd} needs --profile <config.json profile key>"))
    elif cmd == "snapshot":
        from serviceinsights import snapshot
        snapshot.snapshot(argv[1] if len(argv) > 1 else sys.exit("snapshot needs the demo folder (demos/<slug>)"))
    elif cmd == "seed":
        from serviceinsights import seed
        seed.main(argv[1:])
    else:
        sys.exit(f"Unknown command {cmd!r}.\n{__doc__}")


if __name__ == "__main__":
    main(sys.argv[1:])
