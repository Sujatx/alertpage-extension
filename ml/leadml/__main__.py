"""Build the examples table from a snapshot and print the checks report.

uv run python -m leadml [path/to/snapshot.sqlite]    (default: newest in captures/db)
"""

import sys
from pathlib import Path

from leadml.build import build
from leadml.checks import failed_checks, format_report
from leadml.data import derived_path, latest_snapshot


def main(argv: list[str]) -> int:
    snapshot = Path(argv[1]) if len(argv) > 1 else latest_snapshot()
    con, digest, results = build(snapshot)
    con.close()
    print(f'snapshot: {snapshot.name}\nderived:  {derived_path(snapshot).name}\nexamples digest: {digest}\n')
    print(format_report(results))
    if failed := failed_checks(results):
        print(f'\nRejected: {", ".join(failed)}')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
