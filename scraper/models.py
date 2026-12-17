"""
models.py: the standard record every source produces.

A source turns one competition into one CompetitionDocument. Everything after
that (files, report, database, MCP tools) is the same for every source.

Conventions
  dates        ISO text, "2026-01-31"; "" or None when unknown
  stroke       FREE / BACK / BREAST / FLY / IM, relays FREE / MEDLEY; UNKNOWN if not recognised
  gender       races: M / F / MIX / "?"     swimmers: M / F / None
  pool_course  SC (25 m) / LC (50 m) / SCY (25 yards) / None when unknown. Never guess silently.
  distance     metres (yards for SCY); for relays the distance of one leg
  result_time  "25.43", "1:05.43", or DQ / DNS / DNF / NT
  splits       cumulative times joined by ";": "31.02;1:05.43"
  source_id    the id used by the website or file; "" when it has none
  id           numbers given by IdRegistry, only meaningful inside the saved files
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Optional

STROKES = ("FREE", "BACK", "BREAST", "FLY", "IM", "MEDLEY", "UNKNOWN")
COURSES = ("SC", "LC", "SCY")
DISCIPLINES = ("swimming", "masters", "open_water")
AGE_KINDS = ("age", "sum", "birth_year", "open", "unknown")
NON_TIMES = ("DQ", "DSQ", "DNS", "DNF", "NT")


class IdRegistry:
    def __init__(self):
        self._counters: dict[str, int] = {}

    def seed(self, entity: str, current_max: int) -> None:
        self._counters[entity] = max(self._counters.get(entity, 0), current_max)

    def next(self, entity: str) -> int:
        self._counters[entity] = self._counters.get(entity, 0) + 1
        return self._counters[entity]


@dataclass
class Club:
    id:   int
    name: str


@dataclass
class Swimmer:
    id:         int
    source_id:  str            # "" = identified by name + birth year
    full_name:  str
    birth_year: Optional[int]
    club_id:    int
    gender:     Optional[str] = None


@dataclass
class Competition:
    id:          int
    source:      str           # key of the source, e.g. "isr"
    source_id:   str           # the competition's id there
    name:        str
    start_date:  Optional[str] = None
    end_date:    Optional[str] = None
    season:      Optional[int] = None   # named by the year it ends: 2026 = 2025-26
    sport_type:  str = ""
    discipline:  str = "swimming"
    results_ref: str = ""      # where the results are, if that id differs from source_id
    pool_course: Optional[str] = None
    pool_course_source: str = "none"    # override / name / none
    league:      str = "unknown"        # age level, in the source's own words
    league_source: str = "none"         # override / discipline / name / none


@dataclass
class Race:
    id:              int
    competition_id:  int
    source_event_id: str       # unique within the competition
    event_num:       int
    race_date:       str
    distance:        int
    stroke:          str
    category:        str       # text as published, e.g. "Girls 12-13"
    gender:          str
    is_relay:        bool
    start_time:      str = ""
    age_kind:        str = "unknown"    # age: each swimmer's age; sum: relay total of ages;
                                        # birth_year; open: no age limit
    age_min:         Optional[int] = None
    age_max:         Optional[int] = None
    birth_year_min:  Optional[int] = None
    birth_year_max:  Optional[int] = None


@dataclass
class IndividualScore:
    id:           int
    race_id:      int
    swimmer_id:   int
    club_id:      int
    race_date:    str
    heat_num:     int
    lane:         int
    result_time:  str
    place:        Optional[int]
    points:       Optional[int]
    team_points:  Optional[int]
    reaction_time: Optional[str] = None
    splits:       Optional[str] = None


@dataclass
class RelayScore:
    id:           int
    race_id:      int
    club_id:      int
    swimmer_ids:  list[int]    # in leg order
    race_date:    str
    heat_num:     int
    lane:         int
    result_time:  str
    place:        Optional[int]
    points:       Optional[int]
    team_points:  Optional[int]
    splits:       Optional[str] = None


@dataclass
class CompetitionDocument:
    competition:       Competition
    races:             list[Race]             = field(default_factory=list)
    clubs:             list[Club]             = field(default_factory=list)
    swimmers:          list[Swimmer]          = field(default_factory=list)
    individual_scores: list[IndividualScore]  = field(default_factory=list)
    relay_scores:      list[RelayScore]       = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)

    @classmethod
    def from_dict(cls, raw: dict) -> "CompetitionDocument":
        return cls(
            competition=Competition(**raw["competition"]),
            races=[Race(**r) for r in raw.get("races", [])],
            clubs=[Club(**c) for c in raw.get("clubs", [])],
            swimmers=[Swimmer(**s) for s in raw.get("swimmers", [])],
            individual_scores=[IndividualScore(**s) for s in raw.get("individual_scores", [])],
            relay_scores=[RelayScore(**s) for s in raw.get("relay_scores", [])],
        )

    def to_flat_tables(self) -> dict[str, list[dict]]:
        relays = []
        for r in self.relay_scores:
            d = asdict(r)
            d["swimmer_ids"] = " | ".join(str(i) for i in r.swimmer_ids)
            relays.append(d)
        return {
            "competitions":      [asdict(self.competition)],
            "races":             [asdict(r) for r in self.races],
            "clubs":             [asdict(c) for c in self.clubs],
            "swimmers":          [asdict(s) for s in self.swimmers],
            "individual_scores": [asdict(s) for s in self.individual_scores],
            "relay_scores":      relays,
        }
