"""
site.py: the two websites behind Israeli results.

isr.org.il lists the competitions; loglig.com holds their results. Each
isr.org.il competition page embeds the loglig page, which gives the loglig id.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Optional

from bs4 import BeautifulSoup

import http_client
from config import PDF_DIR
from http_client import RateLimited
from sources.base import CompetitionRef
from sources.isr.classify import guess_league, guess_pool_course, list_date_range, parse_gender

log = logging.getLogger(__name__)

BASE_URL = "https://isr.org.il"
HEADERS = {"Accept-Language": "he-IL,he;q=0.9,en;q=0.8"}

# The competition list. cType selects the discipline:
#   1 = pool swimming (age-group, youth, open)   5 = masters
#   2 = open water                               4 = artistic swimming (no times, not supported)
# cYear = season, named by the year it ends: 2026 = season 2025-26; -1 = all seasons,
#         2000 = "past competitions" (before 2019-20).
# cMode = 0 all events, 1 main events only.
COMPETITIONS_URL = BASE_URL + "/competitions.asp?cYear={cyear}&cMonth=0&cType={ctype}&cMode={cmode}&isFinish="
DISCIPLINES = {"swimming": 1, "masters": 5, "open_water": 2}
MODES = {"all": 0, "main": 1}
PAST = 2000

PDF_URL = ("https://loglig.com/Leagues/ExportSwimmingCompetitionResults"
           "?competitionId={id}&culture=he-IL&isSplitResults=false&isByHeat=false")

STROKE_MAP = {
    "חופשי":      "FREE",
    "גב":         "BACK",
    "חזה":        "BREAST",
    "פרפר":       "FLY",
    "מעורב אישי": "IM",
    "מעורב":      "MEDLEY",
}


@dataclass
class RaceMeta:
    """A race on loglig's race list (used by the html way only)."""
    loglig_event_id: str
    event_num:       int
    race_date:       str   # ISO
    distance:        int
    stroke:          str
    category:        str
    gender:          str
    is_relay:        bool
    start_time:      str   # "DD/MM/YYYY HH:MM:SS" as published


def iso_date(text: Optional[str]) -> str:
    """The first DD/MM/YYYY in the text, as ISO; "" when there is none."""
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})", text or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else ""


def list_competitions(disciplines: list[str], seasons: Optional[list[int]], mode: str) -> list[CompetitionRef]:
    """One request per discipline and season; seasons None = all in one request."""
    comps: list[CompetitionRef] = []
    seen: set[str] = set()
    for disc in disciplines:
        for cyear in (seasons or [-1]):
            url = COMPETITIONS_URL.format(ctype=DISCIPLINES[disc], cyear=cyear, cmode=MODES[mode])
            try:
                soup = BeautifulSoup(http_client.get_text(url, headers=HEADERS), "lxml")
            except RateLimited:
                raise
            except Exception as e:
                log.error(f"Failed to load the competition list ({disc}, {cyear}): {e}")
                continue
            found = [c for c in parse_competition_list(soup, disc) if c.source_id not in seen]
            seen.update(c.source_id for c in found)
            log.info(f"  {len(found)} {disc} competitions (season {cyear}, {mode} events)")
            comps.extend(found)
    return comps


def parse_competition_list(soup: BeautifulSoup, discipline: str) -> list[CompetitionRef]:
    comps = []
    for row in soup.select("tr.row"):
        link = row.select_one("td.c-name a")
        match = re.search(r"compID=(\d+)", link["href"]) if link else None
        if not match:
            continue
        icon = row.select_one("td.c-icon img")
        date_td = row.select_one("td.c-date")
        start, end = list_date_range(date_td.get_text(strip=True) if date_td else "")
        isr_id, name = match.group(1), link.get_text(strip=True)
        league, league_src = guess_league(isr_id, name, discipline)
        course, course_src = guess_pool_course(isr_id, name, discipline)
        href = link["href"]
        comps.append(CompetitionRef(
            source_id=isr_id, name=name, start_date=start, end_date=end, discipline=discipline,
            sport_type=icon.get("alt", "") if icon else "", league=league, league_source=league_src,
            pool_course=course, pool_course_source=course_src,
            extra={"url": href if href.startswith("http") else f"{BASE_URL}/{href.lstrip('/')}"}))
    return comps


def resolve(ref: CompetitionRef) -> bool:
    """Find the loglig id on the isr.org.il page. False if the results are not on loglig."""
    try:
        soup = BeautifulSoup(http_client.get_text(ref.extra["url"], timeout=15, cache=True, headers=HEADERS), "lxml")
    except RateLimited:
        raise
    except Exception as e:
        log.warning(f"  Failed to fetch {ref.extra['url']}: {e}")
        return False
    iframe = soup.find("iframe", src=re.compile(r"loglig\.com", re.I))
    if not iframe:
        log.info(f"  SKIP (no loglig page, probably PDF only): {ref.name}")
        return False
    m = re.match(r"(https?://loglig\.com(?::\d+)?)/LeagueTable/AthleticsDisciplines/(\d+)", iframe["src"])
    if not m:
        log.info(f"  SKIP (unexpected loglig url {iframe['src']}): {ref.name}")
        return False
    # old competitions link to port 8090, but the data is also on 2053
    ref.extra["loglig_url"] = m.group(1).replace(":8090", ":2053")
    ref.results_ref = m.group(2)
    return True


def fetch_results_pdf(ref: CompetitionRef) -> bytes:
    """The whole competition's results as one PDF (1 request), kept in data/pdfs.
    A saved PDF is reused once the meet is final."""
    path = PDF_DIR / f"{ref.results_ref}.pdf"
    if path.exists() and ref.is_final() and not http_client.REFRESH_CACHE:
        http_client.STATS["cache_hits"] += 1
        return path.read_bytes()
    data = http_client.get(PDF_URL.format(id=ref.results_ref), timeout=120, headers=HEADERS).content
    if not data.startswith(b"%PDF"):
        raise ValueError(f"loglig did not return a PDF for competition {ref.results_ref}")
    path.write_bytes(data)
    return data


def fetch_race_list(ref: CompetitionRef) -> list[RaceMeta]:
    """Race list from the loglig page; also sets the competition's dates from it."""
    url = f"{ref.extra['loglig_url']}/LeagueTable/AthleticsDisciplines/{ref.results_ref}"
    try:
        soup = BeautifulSoup(http_client.get_text(url, timeout=15, cache=ref.is_final(), headers=HEADERS), "lxml")
    except RateLimited:
        raise
    except Exception as e:
        log.warning(f"  Failed to fetch loglig page for {ref.name}: {e}")
        return []
    select = soup.find("select", id="DateSelectionFilter")
    dates = [d for d in (iso_date(o.get("value", "")) for o in select.find_all("option")) if d] if select else []
    if dates:
        ref.start_date, ref.end_date = dates[0], dates[-1] if len(dates) > 1 else None
    return parse_race_list(soup)


def parse_race_list(soup: BeautifulSoup) -> list[RaceMeta]:
    races = []
    for row in soup.select("table.res-table tbody tr"):
        cells = [td.get_text(strip=True) for td in row.find_all("td")]
        if not cells or not cells[0].isdigit():
            continue
        link = row.find("a", href=re.compile(r"/AthleticsDisciplineResults/\d+"))   # finished races only
        if not link or "ByHeat" in link["href"]:
            continue
        cells += [""] * (5 - len(cells))
        distance, stroke, is_relay = parse_race_name(cells[1])
        races.append(RaceMeta(
            loglig_event_id=re.search(r"/AthleticsDisciplineResults/(\d+)", link["href"]).group(1),
            event_num=int(cells[0]), race_date=iso_date(cells[4]), distance=distance, stroke=stroke,
            category=cells[2], gender=parse_gender(cells[2]), is_relay=is_relay, start_time=cells[4]))
    return races


def parse_race_name(raw: str) -> tuple[int, str, bool]:
    """'4X50 חופשי שליחים' -> (50, 'FREE', True)"""
    raw = raw.strip()
    relay = re.match(r"4[Xx](\d+)", raw)
    plain = re.match(r"(\d+)", raw)
    distance = int(relay.group(1)) if relay else int(plain.group(1)) if plain else 0
    stroke = next((code for word, code in STROKE_MAP.items() if word in raw), "UNKNOWN")
    return distance, stroke, "שליחים" in raw or "מסירות" in raw
