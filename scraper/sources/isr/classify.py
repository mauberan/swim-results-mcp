"""
classify.py: turn the Israeli sites's free-text labels into fields the database can query.

The loglig race list gives each race a category such as "מאסטרס נ 21-99".
Masters, age-group and open meets write categories differently, so everything
here is deliberately forgiving and keeps the raw text next to the parsed value.
`report.py` lists every distinct category with what was parsed from it, so
wrong guesses are easy to spot and fix here.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional


# ── gender ───────────────────────────────────────────────────────

_MIX_WORDS = ("מיקס", "מעורבת", "מעורבים", "mixed", "mix")
_F_WORDS   = ("נשים", "בנות", "נערות", "ילדות", "צעירות", "women", "girls", "female")
_M_WORDS   = ("גברים", "בנים", "נערים", "ילדים", "צעירים", "men", "boys", "male")


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[\s,/()\-–+:]+", (text or "").strip().lower()) if t]


def parse_gender(category: str) -> str:
    """M / F / MIX, or "?" when the category does not say."""
    toks = _tokens(category)
    text = " ".join(toks)
    if any(w in text for w in _MIX_WORDS) or ("מעורב" in toks and "אישי" not in toks):
        return "MIX"
    # check women first: "women" contains "men"
    if any(w in toks for w in _F_WORDS) or "נ" in toks or "נ'" in toks:
        return "F"
    if any(w in toks for w in _M_WORDS) or "ג" in toks or "ג'" in toks:
        return "M"
    return "?"


# ── age category ─────────────────────────────────────────────────

@dataclass
class AgeCategory:
    kind: str                       # age | sum | birth_year | open | unknown
    age_min: Optional[int] = None   # kind age/sum: ages (sum = total of relay swimmers' ages)
    age_max: Optional[int] = None
    birth_year_min: Optional[int] = None   # kind birth_year
    birth_year_max: Optional[int] = None

    def as_race_fields(self) -> dict:
        d = asdict(self)
        return {"age_kind": d.pop("kind"), **d}


_OPEN_WORDS = ("פתוח", "פתוחה", "בוגרים", "בוגרות", "open", "אבסולוטי")


def parse_age_category(category: str, discipline: str = "", is_relay: bool = False) -> AgeCategory:
    text = (category or "").strip()

    years = [int(y) for y in re.findall(r"\b(19[3-9]\d|20[0-4]\d)\b", text)]
    if years:
        return AgeCategory("birth_year", birth_year_min=min(years), birth_year_max=max(years))

    # masters relays use the sum of the 4 swimmers' ages ("120-159")
    sum_kind = "sum" if (is_relay and discipline == "masters") else "age"

    m = re.search(r"(\d{1,3})\s*[-–]\s*(\d{1,3})", text)
    if m:
        lo, hi = sorted((int(m.group(1)), int(m.group(2))))
        if lo >= 72 and is_relay:
            sum_kind = "sum"
        return AgeCategory(sum_kind, lo, hi)

    m = re.search(r"(\d{1,3})\s*(?:\+|ומעלה|and over|& over)", text)
    if m:
        return AgeCategory(sum_kind, int(m.group(1)), None)
    m = re.search(r"(?:עד|under|u)\s*(\d{1,2})\b", text, re.I)
    if m:
        return AgeCategory("age", None, int(m.group(1)))

    if any(w in text.lower() for w in _OPEN_WORDS):
        return AgeCategory("open")

    nums = [int(n) for n in re.findall(r"\b(\d{1,3})\b", text)]
    if len(nums) == 1 and 5 <= nums[0] <= 99:
        return AgeCategory(sum_kind if nums[0] >= 72 and is_relay else "age", nums[0], nums[0])

    if text and not re.search(r"\d", text):
        return AgeCategory("open")      # only a gender word, e.g. "נשים"
    return AgeCategory("unknown")


# ── pool course ──────────────────────────────────────────────────

_SC_WORDS = ("קצרות", "25 מ", "25מ", "חורף", "short course", "scm")
_LC_WORDS = ("ארוכות", "50 מ", "50מ", "קיץ", "long course", "lcm")
COURSE_OVERRIDES = Path(__file__).resolve().parent / "config" / "pool_courses.csv"


def load_course_overrides(path: Path = COURSE_OVERRIDES) -> dict[str, str]:
    """competition id -> SC / LC, from config/pool_courses.csv (columns: competition_id, pool_course, note)."""
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return {r["competition_id"].strip(): r["pool_course"].strip().upper()
                for r in csv.DictReader(fh)
                if r.get("competition_id") and r.get("pool_course", "").strip().upper() in ("SC", "LC")}


def guess_pool_course(isr_id: str, name: str, discipline: str,
                      overrides: Optional[dict[str, str]] = None) -> tuple[Optional[str], str]:
    """(SC / LC / None, source). Source: override | name | none.

    Winter championships are short course and summer ones long course in Israel,
    but league rounds and small meets say nothing: those stay None until someone
    adds them to config/pool_courses.csv. Open water has no pool course.
    """
    if discipline == "open_water":
        return None, "none"
    overrides = load_course_overrides() if overrides is None else overrides
    if isr_id in overrides:
        return overrides[isr_id], "override"
    low = (name or "").lower()
    if any(w in low for w in _SC_WORDS):
        return "SC", "name"
    if any(w in low for w in _LC_WORDS):
        return "LC", "name"
    return None, "none"


# ── league (age level of the competition) ─────────────────────────
#
# ISR runs separate leagues and championships per level. The level is in the
# competition name; config/leagues.csv overrides it per competition.
#   masters        masters (cType 5, or "מאסטרס" in the name)
#   young          צעירים, גילאי/גילאים (8-11 ...), עתודה, פרחי, ילדים
#   youth_senior   נוער, בוגרים ("grown-ups")
#   mixed          words of both young and youth_senior ("צעירים ונוער")
#   open           "פתוחה" / "פתוח" with no level word: everyone may enter
#   unknown        nothing in the name (many club league rounds): add to config/leagues.csv

LEAGUES = ("masters", "young", "youth_senior", "mixed", "open", "unknown")
_YOUNG_WORDS = ("צעירים", "צעירות", "גילאי", "גילאים", "עתודה", "פרחי", "ילדים", "קדטים", "junior")
_YS_WORDS    = ("נוער", "בוגרים", "בוגרות")
_OPEN_COMP_WORDS = ("פתוחה", "פתוח", "open")
LEAGUE_OVERRIDES = Path(__file__).resolve().parent / "config" / "leagues.csv"


def load_league_overrides(path: Path = LEAGUE_OVERRIDES) -> dict[str, str]:
    """competition id -> league, from config/leagues.csv (columns: competition_id, league, note)."""
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return {r["competition_id"].strip(): r["league"].strip().lower()
                for r in csv.DictReader(fh)
                if r.get("competition_id") and r.get("league", "").strip().lower() in LEAGUES}


def guess_league(isr_id: str, name: str, discipline: str,
                 overrides: Optional[dict[str, str]] = None) -> tuple[str, str]:
    """(league, source). Source: override | discipline | name | none."""
    overrides = load_league_overrides() if overrides is None else overrides
    if isr_id in overrides:
        return overrides[isr_id], "override"
    if discipline == "masters":
        return "masters", "discipline"
    n = (name or "").lower()
    if "מאסטרס" in n or "masters" in n:
        return "masters", "name"
    young = any(w in n for w in _YOUNG_WORDS)
    ys = any(w in n for w in _YS_WORDS)
    if young and ys:
        return "mixed", "name"
    if young:
        return "young", "name"
    if ys:
        return "youth_senior", "name"
    if any(w in n.replace("מים פתוחים", "") for w in _OPEN_COMP_WORDS):
        return "open", "name"
    return "unknown", "none"


# ── dates on the isr.org.il list ─────────────────────────────────

def list_date_range(text: str) -> tuple[Optional[str], Optional[str]]:
    """'3.4.2024' / '23-27.12.2025' / '31.1-1.2.2025' -> ISO (start, end)."""
    t = (text or "").strip()
    m = re.fullmatch(r"(\d{1,2})(?:\.(\d{1,2}))?(?:\.(\d{4}))?\s*-\s*(\d{1,2})\.(\d{1,2})\.(\d{4})", t)
    if m:
        d1, m1, y1, d2, m2, y2 = m.groups()
        m1, y1 = m1 or m2, y1 or y2
        return f"{y1}-{int(m1):02d}-{int(d1):02d}", f"{y2}-{int(m2):02d}-{int(d2):02d}"
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", t)
    if m:
        d, mo, y = m.groups()
        iso = f"{y}-{int(mo):02d}-{int(d):02d}"
        return iso, None
    return None, None


# ── applied to every loaded document ─────────────────────────────

def reclassify(comp, races: list) -> None:
    """Re-derive league, course, gender and ages from the raw text, so fixes in this file
    or in config/*.csv apply with ./load, without scraping again."""
    comp.pool_course, comp.pool_course_source = guess_pool_course(comp.source_id, comp.name, comp.discipline)
    comp.league, comp.league_source = guess_league(comp.source_id, comp.name, comp.discipline)
    for r in races:
        a = parse_age_category(r.category, comp.discipline, r.is_relay)
        r.age_kind, r.age_min, r.age_max = a.kind, a.age_min, a.age_max
        r.birth_year_min, r.birth_year_max = a.birth_year_min, a.birth_year_max
        # a relay's gender may come from its title or swimmers, which win over the category
        if not r.is_relay or r.gender == "?":
            g = parse_gender(r.category)
            r.gender = g if g != "?" else r.gender
