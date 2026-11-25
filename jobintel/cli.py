"""Run research and maintenance without opening the dashboard."""

import argparse
import json
import sys
import time

from .notifications import deliver_digest
from .service import discover, export_run, follow_up_alerts
from .store import Store


def tick(store):
    follow_up_alerts(store)
    result = discover(store, trigger="scheduled", only_if_due=True)
    if store.preferences().get("notifications", True):
        deliver_digest(store)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("search", "tick", "worker", "backup", "export"))
    args = parser.parse_args(argv)
    store = Store()
    try:
        if args.action == "worker":
            while True:
                try:
                    result = tick(store)
                    if result["status"] != "Skipped":
                        print(f"Scheduled research: {result['status']}", flush=True)
                except (ValueError, OSError) as exc:
                    print(f"Research worker: {exc}", file=sys.stderr, flush=True)
                time.sleep(60)
        if args.action == "backup":
            print(store.backup())
            return 0
        if args.action == "export":
            runs = store.runs()
            print("\n".join(export_run(store, runs[0]["id"] if runs else "local")))
            return 0
        result = tick(store) if args.action == "tick" else discover(store)
        print(
            json.dumps(
                {k: v for k, v in result.items() if k in ("status", "id", "new", "updated", "seen", "errors")}
            )
        )
        return 1 if result["status"] in ("Failed", "Partial") else 0
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
