"""
html_results.py: loglig result pages, one per race (--via html), with splits from a browser (--splits)

Per race:
  1. requests.get HTML results page  → place, name, club, heat, lane, time, pts, loglig_id, race_date
  2. page.evaluate fetch POST        → splits PDF bytes → PDF.js text extraction
  3. Parse PDF rows → match by result_time → reaction_time + cumulative splits

Splits PDF row structure (3 logical rows per swimmer):
  Row A  (result info):  place/heat/lane/name/club/time/reaction/pts  — layout inconsistent, IGNORED
  Row B  (cumulative):   final_time | ... | 50m_cumul   (texts[0] = final time = match key)
                         len == n_splits  (n_splits from column header row)
  Row C  (lap times):    lap_n | ... | lap_2            (len == n_splits - 1)

n_splits detected from header row where tokens end with "מ'" (e.g. "'50 מ", "'100 מ" ...)
Date extracted from HTML heading: "Competition Name - DD/MM/YYYY"
"""

import logging
import re
from typing import Optional

from bs4 import BeautifulSoup
from playwright.sync_api import Page, sync_playwright

import http_client
from config import USER_AGENT
from http_client import RateLimited
from models import CompetitionDocument, IdRegistry
from sources.base import CompetitionRef, DocumentBuilder
from sources.isr.classify import parse_age_category
from sources.isr.pdf_results import add_row
from sources.isr.site import HEADERS, RaceMeta, iso_date

log = logging.getLogger(__name__)
LOGLIG_FALLBACK = "https://loglig.com:2053"

_TIME_RE  = re.compile(r"^\d{1,2}:\d{2}\.\d{2}$")
_REACT_RE = re.compile(r"^\+\s*\d+\.\d+$")
_DATE_RE  = re.compile(r"\b(\d{2}/\d{2}/\d{4})\b")

# ─────────────────────────────────────────────────────────────────
# Playwright page factory
# ─────────────────────────────────────────────────────────────────

def open_page():
    """(playwright, page): a headless browser, only needed for splits."""
    pw = sync_playwright().start()
    ctx = pw.chromium.launch(headless=True).new_context(user_agent=USER_AGENT, extra_http_headers=HEADERS)
    return pw, ctx.new_page()


def _ensure_pdfjs(page: Page) -> None:
    """Inject PDF.js into the current page if not already present.
    Must be called after every page.goto() since navigation clears injected scripts.
    Checks window.pdfjsLib to avoid double-injection on the same page load.
    """
    page.evaluate("""() => {
        if (window.pdfjsLib) return Promise.resolve();
        return new Promise((resolve, reject) => {
            const s = document.createElement('script');
            s.src = 'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.min.js';
            s.onload = () => {
                pdfjsLib.GlobalWorkerOptions.workerSrc =
                    'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js';
                resolve();
            };
            s.onerror = reject;
            document.head.appendChild(s);
        });
    }""")


# ─────────────────────────────────────────────────────────────────
# Public entry point
# ─────────────────────────────────────────────────────────────────

def parse_competition(source, ref: CompetitionRef, race_list: list[RaceMeta], registry: IdRegistry,
                      page: Optional[Page] = None) -> CompetitionDocument:
    """page=None skips splits and reaction times (no browser)."""
    b = DocumentBuilder(source, ref, registry)
    base = ref.extra.get("loglig_url") or LOGLIG_FALLBACK

    if page is not None:
        # the race list page gives the browser session its cookies for the splits PDFs
        page.goto(f"{base}/LeagueTable/AthleticsDisciplines/{ref.results_ref}",
                  wait_until="domcontentloaded", timeout=30000)
        try:
            page.wait_for_selector("table.res-table", timeout=10000)
            _ensure_pdfjs(page)
        except Exception:
            log.warning(f"  No results table in browser for {ref.name}; continuing without splits")
            page = None

    for meta in race_list:
        race = b.race(meta.distance, meta.stroke, meta.gender, meta.category, meta.is_relay,
                      race_date=meta.race_date, source_event_id=meta.loglig_event_id,
                      event_num=meta.event_num, start_time=meta.start_time,
                      **parse_age_category(meta.category, ref.discipline, meta.is_relay).as_race_fields())
        url = f"{base}/LeagueTable/AthleticsDisciplineResults/{meta.loglig_event_id}"
        try:
            soup = BeautifulSoup(http_client.get_text(url, timeout=15, cache=ref.is_final(), headers=HEADERS), "lxml")
        except RateLimited:
            raise
        except Exception as e:
            log.warning(f"    Race {meta.event_num}: {e}")
            continue
        rows = _parse_html_table(soup)
        if not rows:
            log.warning(f"    Race {meta.event_num}: 0 rows")
            continue
        splits = _fetch_and_parse_splits(page, base, ref.results_ref, meta.loglig_event_id) if page else {}
        race_date = iso_date(_extract_date_from_soup(soup)) or meta.race_date
        for row in rows:
            sp = splits.get(row["result_time"], {})
            more = {} if row["is_relay"] else {"reaction_time": sp.get("reaction")}
            add_row(b, race, row, race_date=race_date, splits=";".join(sp.get("cumul_splits", [])) or None, **more)
    return b.build()


# ─────────────────────────────────────────────────────────────────
# Date extraction from HTML
# ─────────────────────────────────────────────────────────────────

def _extract_date_from_soup(soup: BeautifulSoup) -> Optional[str]:
    """Extract DD/MM/YYYY from page headings (e.g. 'Competition Name - 09/01/2026')."""
    for tag in soup.find_all(["h1", "h2", "h3", "h4"]):
        m = _DATE_RE.search(tag.get_text())
        if m:
            return m.group(1)
    # Fallback: any element with a date pattern
    for tag in soup.find_all(string=_DATE_RE):
        m = _DATE_RE.search(tag)
        if m:
            return m.group(1)
    return None


# ─────────────────────────────────────────────────────────────────
# Splits PDF: fetch via browser session + parse via PDF.js
# ─────────────────────────────────────────────────────────────────

def _fetch_and_parse_splits(page: Page, base: str, loglig_id: str, discipline_id: str) -> dict:
    """
    Returns {result_time: {'reaction': str|None, 'cumul_splits': [str], 'lap_splits': [str]}}
    Keyed by the swimmer's final result_time (= texts[0] of Row B in PDF).
    """
    js = f"""
    async () => {{
        // Fetch splits PDF using active session cookies
        const fd = new FormData();
        fd.append('DisciplineCompetitionId', '{discipline_id}');
        const resp = await fetch(
            '{base}/LeagueTable/ExportSwimmingDisciplineResults'
            + '?leagueId={loglig_id}&IsSplitResults=True',
            {{ method: 'POST', body: fd }}
        );
        if (!resp.ok) return {{ error: 'HTTP ' + resp.status }};
        const buf = await resp.arrayBuffer();
        if (String.fromCharCode(...new Uint8Array(buf, 0, 4)) !== '%PDF')
            return {{ error: 'not a PDF' }};

        // Parse with PDF.js, group items by Y coordinate
        const pdfDoc = await pdfjsLib.getDocument({{ data: buf }}).promise;
        const allRows = [];
        for (let p = 1; p <= pdfDoc.numPages; p++) {{
            const pg = await pdfDoc.getPage(p);
            const content = await pg.getTextContent();
            const byY = {{}};
            for (const item of content.items) {{
                const key = Math.round(item.transform[5] / 3) * 3;
                if (!byY[key]) byY[key] = [];
                byY[key].push({{ text: item.str.trim(), x: item.transform[4] }});
            }}
            for (const [y, items] of Object.entries(byY).sort((a,b) => b[0]-a[0])) {{
                const texts = items.sort((a,b) => a.x-b.x).map(i => i.text).filter(t => t);
                if (texts.length) allRows.push({{ y: parseInt(y), texts }});
            }}
        }}
        return {{ rows: allRows }};
    }}
    """
    http_client.pace()
    try:
        result = page.evaluate(js)
    except Exception as e:
        log.warning(f"    PDF.js error for {discipline_id}: {e}")
        return {}

    if not result or result.get("error"):
        log.warning(f"    Splits fetch failed for {discipline_id}: {result}")
        return {}

    return _parse_splits_rows(result["rows"])


def _parse_splits_rows(rows: list) -> dict:
    """
    Parse PDF.js rows into splits map keyed by result_time (final cumulative time).

    Row B (cumulative splits): all tokens match time pattern, len == n_splits
      texts[0] = final time (highest value, used as match key)
      texts[-1] = first 50m split
    Row C (lap times): all tokens match time pattern OR are negative-lap artifacts,
      len == n_splits - 1  (one fewer than Row B)

    n_splits = number of split-distance columns in header row
    (header row contains tokens ending with "מ'" like "'50 מ", "'100 מ")
    """
    # Detect n_splits from the distance header row.
    # Header tokens match pattern: "'NNN מ" — starts with apostrophe, ends with " מ"
    _split_header_re = re.compile(r"^'\d+\s+מ$")
    n_splits = 0
    for row in rows:
        matching = [t for t in row["texts"] if _split_header_re.match(t)]
        if len(matching) >= 2 and len(matching) == len(row["texts"]):
            n_splits = len(matching)
            log.debug(f"    n_splits={n_splits} from header: {row['texts']}")
            break

    if not n_splits:
        log.debug("    n_splits not found — skipping splits parse")
        return {}

    splits_map = {}
    i = 0

    while i < len(rows):
        row = rows[i]
        texts = row["texts"]

        # Identify Row B: all tokens are valid times AND len == n_splits
        if len(texts) == n_splits and all(_TIME_RE.match(t) for t in texts):
            final_time = texts[0]   # first token = highest cumulative = final time
            cumul = list(reversed(texts))  # reverse to ascending order: 50m, 100m, ..., final

            # Row C is the next row: len == n_splits - 1, all time-like tokens
            laps = []
            row_c_found = False
            if i + 1 < len(rows):
                next_texts = rows[i + 1]["texts"]
                if len(next_texts) == n_splits - 1 and all(_TIME_RE.match(t) for t in next_texts):
                    laps = list(reversed(next_texts))
                    row_c_found = True

            # Reaction time: scan backwards from Row B for a "+ 0.xx" token
            reaction = None
            for j in range(i - 1, max(-1, i - 4), -1):
                react = next((t for t in rows[j]["texts"] if _REACT_RE.match(t)), None)
                if react:
                    reaction = re.sub(r"\s+", "", react)  # "+0.70"
                    break

            splits_map[final_time] = {
                "reaction":     reaction,
                "cumul_splits": cumul,
                "lap_splits":   laps,
            }
            i += 2 if row_c_found else 1
        else:
            i += 1

    return splits_map


# ─────────────────────────────────────────────────────────────────
# HTML table parser
# ─────────────────────────────────────────────────────────────────

def _parse_html_table(soup: BeautifulSoup) -> list[dict]:
    """
    Parse all result rows from the page.

    IMPORTANT: a page may contain multiple table.res-table elements
    (e.g. one per heat, or one per date-filter section).  We must
    derive expected_n, is_relay, and has_team_pts independently
    per table — if we merge all headers across all tables the count
    is wrong and every row gets rejected by the len-check.
    """
    rows = []

    for table in soup.select("table.res-table"):
        headers      = [th.get_text(strip=True) for th in table.select("thead th")]
        if not headers:
            continue
        is_relay     = "שנת לידה" not in headers
        has_team_pts = "ניקוד קבוצתי" in headers
        expected_n   = len(headers)

        for tr in table.select("tbody tr"):
            cells = tr.find_all("td")
            if len(cells) != expected_n:
                continue

            def cell(i): return cells[i].get_text(strip=True)
            def cint(i):
                try: return int(cells[i].get_text(strip=True))
                except: return None

            place = cint(0)
            if place is None:
                continue

            if not is_relay:
                name_tag = cells[1].find("a", href=re.compile(r"/Players/Details/"))
                rows.append({
                    "is_relay":    False,
                    "place":       place,
                    "loglig_id":   _player_id(name_tag),
                    "name":        name_tag.get_text(strip=True) if name_tag else cell(1),
                    "birth_year":  cint(2),
                    "club":        cell(3),
                    "heat":        cint(4) or 1,
                    "lane":        cint(5) or 0,
                    "result_time": cell(6),
                    "points":      cint(7),
                    "team_points": cint(8) if has_team_pts else None,
                })
            else:
                links = cells[1].find_all("a", href=re.compile(r"/Players/Details/"))
                rows.append({
                    "is_relay":    True,
                    "place":       place,
                    "names":       [a.get_text(strip=True).rstrip(",").strip() for a in links],
                    "loglig_ids":  [_player_id(a) for a in links],
                    "club":        cell(2),
                    "heat":        cint(3) or 1,
                    "lane":        cint(4) or 0,
                    "result_time": cell(5),
                    "points":      cint(6),
                    "team_points": cint(7) if has_team_pts else None,
                })

    return rows


def _player_id(a_tag) -> str:
    m = re.search(r"/Players/Details/(\d+)", a_tag.get("href", "")) if a_tag else None
    return m.group(1) if m else ""
