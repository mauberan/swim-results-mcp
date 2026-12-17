"""
competitions.py: list a source's competitions with the league and pool course
they would get, without downloading any results.

  python competitions.py --source isr --seasons 2024-2026   -> data/report/<source>_competitions.csv

Use it to find competitions whose league or course is unknown.
"""
from __future__ import annotations

import argparse
import collections
import csv

from config import DATA_DIR
from pipeline import parse_seasons
from sources import DEFAULT_SOURCE, SOURCES, get_source


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", choices=list(SOURCES), default=DEFAULT_SOURCE)
    ap.add_argument("--seasons", help="2024-2026, or 2025,2027, or all (default: last 5 seasons)")
    known, _ = ap.parse_known_args()
    source = get_source(known.source)
    source.add_arguments(ap)
    a = ap.parse_args()
    source.configure(a)

    cols = ["source_id", "discipline", "start_date", "end_date", "name", "league", "league_source",
            "pool_course", "pool_course_source"]
    refs = sorted(source.list_competitions(parse_seasons(a.seasons, source)),
                  key=lambda r: (r.start_date or "", r.source_id))
    path = DATA_DIR / "report" / f"{source.key}_competitions.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        w.writerows([getattr(r, c) or "" for c in cols] for r in refs)

    print(f"{len(refs)} competitions -> {path}")
    for (d, league), n in sorted(collections.Counter((r.discipline, r.league) for r in refs).items()):
        print(f"  {d:11} {league:13} {n}")
    print(f"  pool course unknown: {sum(1 for r in refs if not r.pool_course and r.discipline != 'open_water')}")


if __name__ == "__main__":
    main()
