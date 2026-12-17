"""
A complete, small source to copy from. It reads invented meets from CSV files
in meets/, so it works without any website:

    ./scrape --source example --no-db

A source for a website looks the same. list_competitions() and fetch() would
download pages with http_client.get_text(url, cache=ref.is_final()), and parse()
would read HTML or a PDF instead of CSV rows.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

from sources.base import CompetitionRef, DocumentBuilder, Source

MEETS = Path(__file__).resolve().parent / "meets"

# this "federation's" words -> the standard values in models.py
STROKES = {"Freestyle": "FREE", "Backstroke": "BACK", "Breaststroke": "BREAST",
           "Butterfly": "FLY", "Medley": "IM", "Medley Relay": "MEDLEY", "Freestyle Relay": "FREE"}
GENDERS = {"Girls": "F", "Women": "F", "Boys": "M", "Men": "M", "Mixed": "MIX"}


class ExampleSource(Source):
    key = "example"
    name = "Example Swimming League (invented data)"
    country = "Nowhere"
    language = "English"
    season_start_month = 9
    notes = "Invented swimmers, for trying the tools."

    # 1. which competitions exist
    def list_competitions(self, seasons=None):
        refs = []
        with (MEETS / "meets.csv").open(encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                if seasons is None or self.season_of(row["start"]) in seasons:
                    refs.append(CompetitionRef(
                        source_id=row["id"], name=row["name"], start_date=row["start"],
                        end_date=row["end"] or None, league=row["league"], league_source="name",
                        pool_course=row["course"] or None, pool_course_source="name"))
        return refs

    # 2. the results of one competition, as published
    def fetch(self, ref):
        path = MEETS / f"{ref.source_id}.csv"
        if not path.exists():
            return None                       # no results: remembered, not asked for again
        with path.open(encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))

    # 3. the published rows -> the standard record
    def parse(self, ref, raw, registry):
        b = DocumentBuilder(self, ref, registry)
        races = {}
        for row in raw:
            key = row["event"], row["category"]
            if key not in races:
                races[key] = self._race(b, *key)
            race = races[key]
            place = int(row["place"]) if row["place"] else None
            names = [self._swimmer(x) for x in row["swimmers"].split(" / ")]
            if race.is_relay:
                b.relay(race, row["club"], names, row["time"], place=place, lane=int(row["lane"]))
            else:
                name, birth_year = names[0]
                b.result(race, name, row["club"], row["time"], birth_year=birth_year,
                         place=place, lane=int(row["lane"]))
        return b.build()

    @staticmethod
    def _race(b, event, category):
        """'4x50 Medley Relay', 'Girls 12-13'"""
        m = re.match(r"(4x)?(\d+) (.+)", event)
        ages = re.search(r"(\d+)-(\d+)", category)
        return b.race(
            distance=int(m.group(2)), stroke=STROKES.get(m.group(3), "UNKNOWN"), is_relay=bool(m.group(1)),
            gender=GENDERS.get(category.split()[0], "?"), category=category,
            age_kind="age" if ages else "open",
            age_min=int(ages.group(1)) if ages else None, age_max=int(ages.group(2)) if ages else None)

    @staticmethod
    def _swimmer(text):
        """'Ada Example (2013)' -> ('Ada Example', 2013)"""
        m = re.match(r"(.+) \((\d{4})\)$", text)
        return (m.group(1), int(m.group(2))) if m else (text, None)
