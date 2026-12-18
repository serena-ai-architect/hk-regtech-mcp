"""Run the Trust Broker scenario suite and print a results table.

python -m evals.run            # plain table
python -m evals.run --markdown # table for docs
"""

from __future__ import annotations

import asyncio
import sys

from evals.scenarios import SCENARIOS, Lab


async def run_all() -> list[tuple[str, str, str, str, str]]:
    rows = []
    for sc in SCENARIOS:
        try:
            await sc.run(Lab())
            outcome = "pass"
        except AssertionError as exc:
            outcome = f"FAIL {exc}".strip()
        except Exception as exc:  # noqa: BLE001 - report, do not stop the suite
            outcome = f"ERROR {type(exc).__name__}: {exc}"
        rows.append((sc.id, sc.category, sc.title, sc.controls, outcome))
    return rows


def main() -> int:
    rows = asyncio.run(run_all())
    passed = sum(1 for r in rows if r[4] == "pass")
    if "--markdown" in sys.argv:
        print("| ID | Category | Scenario | Controls | Result |")
        print("|----|----------|----------|----------|--------|")
        for id_, category, title, controls, outcome in rows:
            print(f"| {id_} | {category} | {title} | {controls} | {outcome} |")
    else:
        for id_, category, title, controls, outcome in rows:
            mark = "✓" if outcome == "pass" else "✗"
            print(f" {mark} {id_:<7} {category:<12} {title}")
            if outcome != "pass":
                print(f"           {outcome}")
    print(f"\n{passed}/{len(rows)} scenarios passed")
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
