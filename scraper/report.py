"""
report.py: check scraped output before loading it anywhere.

Reads the saved JSON files (data/json/<source>/*.json), applies the same classification
as the DB load, and writes:

  data/report/report.md        one page to read: per competition, categories, issues, samples
  data/report/competitions.csv one row per competition
  data/report/categories.csv   every distinct race category with what was parsed from it
  data/report/issues.csv       every row that looks wrong

  python report.py                      all saved competitions
  python report.py --source isr --competitions 472,13
"""
from __future__ import annotations

import argparse
import collections
import csv
import re
from dataclasses import asdict
from pathlib import Path

from config import DATA_DIR
from models import NON_TIMES
from sources import SOURCES
from storage import load_document, saved_paths

OUT = DATA_DIR / "report"
TIME_RE = re.compile(r"^(\d{1,3}:)?\d{1,2}\.\d{2}$")


def build(source: str | None, competition_ids: set[str] | None) -> dict:
    comps, cats, issues, samples = [], collections.Counter(), [], []
    cat_info = {}
    for path in saved_paths(source):
        if competition_ids and path.stem not in competition_ids:
            continue
        doc = load_document(path)
        comp, races, raw = doc.competition, doc.races, asdict(doc)
        race_by_id = {r.id: r for r in races}
        swimmers = {s["id"]: s for s in raw.get("swimmers", [])}
        clubs = {c["id"]: c["name"] for c in raw.get("clubs", [])}
        ind = raw.get("individual_scores", [])
        rel = raw.get("relay_scores", [])
        per_race = collections.Counter(s["race_id"] for s in ind + rel)

        def issue(kind, detail, race=None):
            issues.append({"source": comp.source, "competition_id": comp.source_id, "competition": comp.name, "kind": kind,
                           "event": f"#{race.event_num} {race.distance} {race.stroke} {race.category}" if race else "",
                           "detail": detail})

        for r in races:
            key = (comp.discipline, r.category, r.is_relay)
            cats[key] += 1
            cat_info[key] = r
            if r.stroke == "UNKNOWN":
                issue("stroke unknown", "race name not recognised", r)
            if r.distance == 0:
                issue("distance 0", "race name not recognised", r)
            if r.gender == "?":
                issue("gender unknown", "category has no gender word", r)
            if r.age_kind == "unknown":
                issue("age category unknown", "", r)
            if per_race[r.id] == 0:
                issue("no results", "race listed with a results link but 0 rows parsed", r)
            if r.stroke == "MEDLEY" and not r.is_relay:
                issue("relay not flagged", "medley relay stroke on a non-relay race", r)

        bad_time = no_by = 0
        for s in ind:
            t = (s.get("result_time") or "").strip()
            if t.upper() not in NON_TIMES and not TIME_RE.match(t):
                bad_time += 1
                if bad_time <= 5:
                    issue("unparsed time", repr(t), race_by_id.get(s["race_id"]))
            sw = swimmers.get(s["swimmer_id"], {})
            if not sw.get("birth_year"):
                no_by += 1
        if no_by:
            issue("no birth year", f"{no_by} individual results")
        for s in rel:
            if len(s.get("swimmer_ids", [])) != 4 and s.get("result_time") not in NON_TIMES:
                issue("relay swimmers != 4", f"{len(s.get('swimmer_ids', []))} swimmers, "
                      f"{clubs.get(s['club_id'], '?')} {s.get('result_time')}", race_by_id.get(s["race_id"]))

        # a few example rows: the first 3 results of the first 3 races with results
        shown = 0
        for r in races:
            rows = sorted([s for s in ind + rel if s["race_id"] == r.id],
                          key=lambda s: (s.get("place") is None, s.get("place") or 0))[:3]
            if not rows:
                continue
            for s in rows:
                if "swimmer_ids" in s:
                    who = ", ".join(swimmers.get(i, {}).get("full_name", "?") for i in s["swimmer_ids"])
                    by = ""
                else:
                    sw = swimmers.get(s["swimmer_id"], {})
                    who, by = sw.get("full_name", "?"), sw.get("birth_year") or ""
                samples.append({"source": comp.source, "competition_id": comp.source_id, "event": f"#{r.event_num} {r.distance} {r.stroke} {r.gender} {r.category}",
                                "place": s.get("place"), "swimmer(s)": who, "born": by,
                                "club": clubs.get(s["club_id"], "?"), "time": s.get("result_time"),
                                "date": s.get("race_date")})
            shown += 1
            if shown == 3:
                break

        comps.append({
            "source": comp.source, "competition_id": comp.source_id, "discipline": comp.discipline, "league": comp.league,
            "league_source": comp.league_source, "name": comp.name,
            "dates": " to ".join(d for d in (comp.start_date, comp.end_date) if d), "pool_course": comp.pool_course or "?",
            "course_source": comp.pool_course_source, "races": len(races),
            "races_with_results": sum(1 for r in races if per_race[r.id]),
            "individual_results": len(ind), "relay_results": len(rel),
            "swimmers": len(swimmers), "clubs": len(clubs),
            "with_splits": sum(1 for s in ind if s.get("splits")),
        })

    categories = []
    for (disc, cat, is_relay), n in sorted(cats.items()):
        r = cat_info[(disc, cat, is_relay)]
        ages = (f"{r.age_min if r.age_min is not None else ''}-{r.age_max if r.age_max is not None else ''}"
                if r.age_kind in ("age", "sum") else
                f"{r.birth_year_min}-{r.birth_year_max}" if r.age_kind == "birth_year" else "")
        categories.append({"discipline": disc, "category": cat, "relay": "yes" if is_relay else "",
                           "races": n, "gender": r.gender, "age_kind": r.age_kind, "range": ages})
    return {"competitions": comps, "categories": categories, "issues": issues, "samples": samples}


def _csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8-sig")
        return
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def _md_table(rows: list[dict], cols: list[str] | None = None) -> str:
    if not rows:
        return "_none_\n"
    cols = cols or list(rows[0])
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        out.append("| " + " | ".join(str(r.get(c, "")).replace("|", "/") for c in cols) + " |")
    return "\n".join(out) + "\n"


def write(rep: dict) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    _csv(OUT / "competitions.csv", rep["competitions"])
    _csv(OUT / "categories.csv", rep["categories"])
    _csv(OUT / "issues.csv", rep["issues"])
    _csv(OUT / "samples.csv", rep["samples"])

    kinds = collections.Counter(i["kind"] for i in rep["issues"])
    md = ["# Scraper output check\n",
          f"{len(rep['competitions'])} competitions, "
          f"{sum(c['individual_results'] for c in rep['competitions'])} individual results, "
          f"{sum(c['relay_results'] for c in rep['competitions'])} relay results.\n",
          "## 1. Competitions\n",
          "Check: discipline, **league** (`unknown` = add it to the source's `leagues.csv`, if it has one), dates and **pool_course** (`?` = unknown, add it to "
          "its `pool_courses.csv`). `races_with_results` should equal `races`.\n",
          _md_table(rep["competitions"]),
          "\n## 2. Race categories and how they were read\n",
          "Check every row: is the gender right? Is the age range right? `age_kind`: "
          "`age` = each swimmer's age, `sum` = relay total of ages, `birth_year`, `open`, "
          "`unknown` = not understood (fix in the source's code).\n",
          _md_table(rep["categories"]),
          "\n## 3. Issues\n",
          _md_table([{"kind": k, "count": n} for k, n in kinds.most_common()]),
          "\nFull list in `issues.csv`. First 40:\n",
          _md_table(rep["issues"][:40]),
          "\n## 4. Sample results (top 3 of the first 3 races per competition)\n",
          "Compare a few against the website.\n",
          _md_table(rep["samples"])]
    path = OUT / "report.md"
    path.write_text("\n".join(md), encoding="utf-8")
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", choices=list(SOURCES), default=None, help="default: all")
    ap.add_argument("--competitions", default=None, help="comma list of competition ids")
    a = ap.parse_args()
    ids = {c.strip() for c in a.competitions.split(",")} if a.competitions else None
    rep = build(a.source, ids)
    p = write(rep)
    print(f"{len(rep['competitions'])} competitions, {len(rep['issues'])} issues -> {p}")
