"""
base.py: what a source (one results website or file format) has to provide.

To add one: copy sources/example/, implement the three methods, and register
the class in sources/__init__.py. The README section "Add your own source"
walks through it.
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional

from models import (AGE_KINDS, COURSES, DISCIPLINES, NON_TIMES, STROKES, Club, Competition,
                    CompetitionDocument, IdRegistry, IndividualScore, Race, RelayScore, Swimmer)


@dataclass
class CompetitionRef:
    """One competition on the source's list, before its results are downloaded."""
    source_id:   str
    name:        str
    start_date:  Optional[str] = None     # ISO
    end_date:    Optional[str] = None
    discipline:  str = "swimming"
    sport_type:  str = ""
    league:      str = "unknown"
    league_source: str = "none"
    pool_course: Optional[str] = None
    pool_course_source: str = "none"
    results_ref: str = ""
    extra:       dict[str, Any] = field(default_factory=dict)   # anything else the source needs

    def has_started(self) -> bool:
        return not self.start_date or self.start_date <= dt.date.today().isoformat()

    def is_final(self) -> bool:
        """Ended more than 3 days ago (or date unknown): results won't change, safe to cache."""
        last = self.end_date or self.start_date
        return not last or last < (dt.date.today() - dt.timedelta(days=3)).isoformat()


class Source(ABC):
    key: str = ""                 # short id, stored with every competition: "isr"
    name: str = ""                # "Israel Swimming Association"
    country: str = ""             # "Israel"
    language: str = ""            # language of the names, so the AI client searches in it
    home_url: str = ""
    notes: str = ""               # terms the AI client should know (leagues, category words)
    season_start_month: int = 9   # 1 = seasons are calendar years

    # ── the three things a source must do ────────────────────────
    @abstractmethod
    def list_competitions(self, seasons: Optional[list[int]] = None) -> list[CompetitionRef]:
        """Competitions of these seasons (None = all)."""

    @abstractmethod
    def fetch(self, ref: CompetitionRef) -> Any:
        """Download one competition's results with http_client, or read a file.
        Return whatever parse() needs, or None if it has no results."""

    @abstractmethod
    def parse(self, ref: CompetitionRef, raw: Any, registry: IdRegistry) -> CompetitionDocument:
        """Turn it into the standard record; DocumentBuilder does the bookkeeping."""

    # ── optional ─────────────────────────────────────────────────
    def add_arguments(self, ap: argparse.ArgumentParser) -> None:
        """Extra ./scrape options for this source."""

    def configure(self, args: argparse.Namespace) -> None:
        """Receives the parsed options."""

    def reclassify(self, doc: CompetitionDocument) -> None:
        """Re-derive league, course, ages... from the raw text of a saved competition,
        so that fixes apply with ./load, without downloading anything."""

    def close(self) -> None:
        """Called at the end of a run."""

    # ── seasons ──────────────────────────────────────────────────
    def season_of(self, iso_date: Optional[str]) -> Optional[int]:
        """Season named by the year it ends."""
        if not iso_date:
            return None
        d = dt.date.fromisoformat(iso_date)
        return d.year + 1 if 1 < self.season_start_month <= d.month else d.year


class DocumentBuilder:
    """Builds a CompetitionDocument: gives out ids and lists each club and swimmer once."""

    def __init__(self, source: Source, ref: CompetitionRef, registry: IdRegistry):
        self.registry = registry
        self._clubs: dict[str, Club] = {}
        self._swimmers: dict[tuple, Swimmer] = {}
        self.competition = Competition(
            id=registry.next("competition"), source=source.key, source_id=ref.source_id,
            name=ref.name, start_date=ref.start_date, end_date=ref.end_date,
            season=source.season_of(ref.start_date), sport_type=ref.sport_type,
            discipline=ref.discipline, results_ref=ref.results_ref,
            pool_course=ref.pool_course, pool_course_source=ref.pool_course_source,
            league=ref.league, league_source=ref.league_source)
        self.doc = CompetitionDocument(competition=self.competition)

    def race(self, distance: int, stroke: str, gender: str = "?", category: str = "",
             is_relay: bool = False, race_date: Optional[str] = None, **more) -> Race:
        n = len(self.doc.races) + 1
        more.setdefault("event_num", n)
        more.setdefault("source_event_id", str(n))
        race = Race(id=self.registry.next("race"), competition_id=self.competition.id,
                    race_date=race_date or self.competition.start_date or "", distance=distance,
                    stroke=stroke, category=category, gender=gender, is_relay=is_relay, **more)
        self.doc.races.append(race)
        return race

    def result(self, race: Race, name: str, club: str, time: str, birth_year: Optional[int] = None,
               place: Optional[int] = None, heat: int = 1, lane: int = 0, swimmer_source_id: str = "",
               points: Optional[int] = None, team_points: Optional[int] = None,
               reaction_time: Optional[str] = None, splits: Optional[str] = None,
               race_date: Optional[str] = None) -> IndividualScore:
        c = self._club(club)
        s = self._swimmer(name, birth_year, swimmer_source_id, c, race.gender)
        score = IndividualScore(
            id=self.registry.next("individual_score"), race_id=race.id, swimmer_id=s.id, club_id=c.id,
            race_date=race_date or race.race_date, heat_num=heat, lane=lane, result_time=time,
            place=place, points=points, team_points=team_points, reaction_time=reaction_time, splits=splits)
        self.doc.individual_scores.append(score)
        return score

    def relay(self, race: Race, club: str, swimmers: list[tuple], time: str,
              place: Optional[int] = None, heat: int = 1, lane: int = 0,
              points: Optional[int] = None, team_points: Optional[int] = None,
              splits: Optional[str] = None, race_date: Optional[str] = None) -> RelayScore:
        """swimmers: (name, birth year or None[, source id]) in leg order."""
        c = self._club(club)
        legs = [self._swimmer(s[0], s[1], s[2] if len(s) > 2 else "", c, race.gender) for s in swimmers]
        score = RelayScore(
            id=self.registry.next("relay_score"), race_id=race.id, club_id=c.id,
            swimmer_ids=[s.id for s in legs], race_date=race_date or race.race_date, heat_num=heat,
            lane=lane, result_time=time, place=place, points=points, team_points=team_points, splits=splits)
        self.doc.relay_scores.append(score)
        return score

    def build(self) -> CompetitionDocument:
        self.doc.clubs = list(self._clubs.values())
        self.doc.swimmers = list(self._swimmers.values())
        return self.doc

    def _club(self, name: str) -> Club:
        key = name.strip().lower()
        if key not in self._clubs:
            self._clubs[key] = Club(id=self.registry.next("club"), name=name.strip())
        return self._clubs[key]

    def _swimmer(self, name, birth_year, source_id, club, race_gender) -> Swimmer:
        key = ("id", source_id) if source_id else ("name", name, birth_year)
        if key not in self._swimmers:
            self._swimmers[key] = Swimmer(id=self.registry.next("swimmer"), source_id=source_id,
                                          full_name=name, birth_year=birth_year, club_id=club.id)
        s = self._swimmers[key]
        if race_gender in ("M", "F") and s.gender is None:
            s.gender = race_gender
        return s


# ── contract check ───────────────────────────────────────────────

_TIME = re.compile(r"^(\d{1,3}:)?\d{1,2}\.\d{2}$")


def _iso(d: Optional[str]) -> bool:
    try:
        return not d or bool(dt.date.fromisoformat(d))
    except ValueError:
        return False


def check_document(doc: CompetitionDocument) -> list[str]:
    """Everything that breaks the rules in models.py; an empty list means the record is valid.
    Use it in the tests of a new source."""
    out: list[str] = []
    c = doc.competition
    if not c.source or not c.source_id or not c.name:
        out.append("competition needs source, source_id and name")
    if not _iso(c.start_date) or not _iso(c.end_date):
        out.append(f"competition dates are not ISO: {c.start_date!r} {c.end_date!r}")
    if c.pool_course is not None and c.pool_course not in COURSES:
        out.append(f"pool_course {c.pool_course!r}")
    if c.discipline not in DISCIPLINES:
        out.append(f"discipline {c.discipline!r}")
    races = {r.id: r for r in doc.races}
    if len({r.source_event_id for r in doc.races}) != len(doc.races):
        out.append("source_event_id is not unique")
    for r in doc.races:
        if r.stroke not in STROKES:
            out.append(f"race {r.event_num}: stroke {r.stroke!r}")
        if r.gender not in ("M", "F", "MIX", "?"):
            out.append(f"race {r.event_num}: gender {r.gender!r}")
        if r.age_kind not in AGE_KINDS:
            out.append(f"race {r.event_num}: age_kind {r.age_kind!r}")
        if not _iso(r.race_date):
            out.append(f"race {r.event_num}: date {r.race_date!r}")
    swimmers, clubs = {s.id for s in doc.swimmers}, {x.id for x in doc.clubs}
    for s in doc.individual_scores + doc.relay_scores:
        relay = isinstance(s, RelayScore)
        where = f"{'relay' if relay else 'result'} {s.id}"
        if s.race_id not in races:
            out.append(f"{where}: unknown race")
        elif races[s.race_id].is_relay != relay:
            out.append(f"{where}: relay and individual results are mixed up")
        if s.club_id not in clubs:
            out.append(f"{where}: unknown club")
        if not set(s.swimmer_ids if relay else [s.swimmer_id]) <= swimmers:
            out.append(f"{where}: unknown swimmer")
        if s.result_time not in NON_TIMES and not _TIME.match(s.result_time or ""):
            out.append(f"{where}: time {s.result_time!r}")
    return out
