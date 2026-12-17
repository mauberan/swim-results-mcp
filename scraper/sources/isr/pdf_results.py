"""
pdf_results.py: read loglig's one-PDF-per-competition results export.

  https://loglig.com/Leagues/ExportSwimmingCompetitionResults
      ?competitionId=<loglig id>&culture=he-IL&isSplitResults=false&isByHeat=false

One request per competition instead of one (or two) per race. The PDF has no
loglig swimmer ids, so swimmers are identified by name + birth year (relay
swimmers too: the PDF lists their birth years).

The PDF stores Hebrew in visual order (characters and words right-to-left as
drawn). Each line is rebuilt in reading order from the word positions, and each
word of a result row is put in its column by its x position under the header.
Text that wrapped onto the line above or below (long names) is merged back.
"""
from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass, field
from typing import Optional

from sources.base import DocumentBuilder
from sources.isr.classify import parse_age_category, parse_gender
from sources.isr.site import iso_date, parse_race_name

log = logging.getLogger(__name__)

_HEB = re.compile(r"[֐-׿]")
_TIME = re.compile(r"^\d{1,2}:\d{2}[.:]\d{1,2}$|^\d{1,2}\.\d{1,2}$")
_NON_TIME = {"NS", "DNS", "DQ", "DSQ", "DNF", "SCR", "NT"}
_YEAR = re.compile(r"^(19[2-9]\d|20[0-4]\d)$")
_DATE = re.compile(r"\d{2}/\d{2}/\d{4}")
_TITLE = re.compile(r"^(4\s*[xX]\s*\d+|\d{2,4})\s+\S")


@dataclass
class Word:
    text: str
    x0: float
    x1: float
    top: float

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class Line:
    words: list[Word]                    # in reading order (right to left)
    top: float

    @property
    def tokens(self) -> list[str]:
        return [w.text for w in self.words]

    @property
    def text(self) -> str:
        return " ".join(self.tokens)


@dataclass
class ParsedEvent:
    title: str                           # e.g. "50 חופשי - בנות 9-13", "4X50 חופשי שליחים"
    category: str                        # e.g. "בנות 9-13", "מאסטרס ג 21-29"
    race_date: str = ""                  # DD/MM/YYYY when the PDF gives it
    start_time: str = ""
    is_relay: bool = False
    rows: list[dict] = field(default_factory=list)


@dataclass
class ParsedCompetition:
    name: str = ""
    dates: list[str] = field(default_factory=list)       # DD/MM/YYYY
    events: list[ParsedEvent] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# ── visual -> reading order ──────────────────────────────────────

def _logical(word: str) -> str:
    return word[::-1] if _HEB.search(word) else word


def _lines(page) -> list[Line]:
    raw = page.extract_words(keep_blank_chars=False, use_text_flow=False, x_tolerance=1.5)
    raw.sort(key=lambda w: (round(w["top"]), w["x0"]))
    groups: list[list[dict]] = []
    for w in raw:
        if groups and abs(groups[-1][0]["top"] - w["top"]) <= 2.5:
            groups[-1].append(w)
        else:
            groups.append([w])
    lines = []
    for g in groups:
        g.sort(key=lambda w: -w["x0"])                         # right to left
        words = [Word(_logical(w["text"]), w["x0"], w["x1"], w["top"]) for w in g]
        # runs of Latin words ("TLV SWIM") are left-to-right inside the RTL line
        out, run = [], []
        for w in words:
            if re.search(r"[A-Za-z]", w.text) and not _HEB.search(w.text) and not _TIME.match(w.text):
                run.append(w)
            else:
                out.extend(reversed(run)); run = []
                out.append(w)
        out.extend(reversed(run))
        lines.append(Line(out, g[0]["top"]))
    return lines


# ── column layout from the header ────────────────────────────────

_IND_COLS = {"מקום": "place", "מיקום": "place", "מקצה": "heat", "מסלול": "lane", "משפחה": "last", "פרטי": "first",
             "לידה": "year", "מועדון": "club", "תוצאה": "time", "ניקוד": "points"}
_REL_COLS = {"משפחה": "last", "פרטי": "first", "לידה": "year"}


def _columns(words: list[Word], names: dict[str, str]) -> dict[str, float]:
    cols: dict[str, float] = {}
    for w in words:
        if w.text in names and names[w.text] not in cols:
            cols[names[w.text]] = w.xc
    return cols


_NUM_COLS = {"place", "heat", "lane", "points"}
_TEXT_COLS = {"last", "first", "club"}


def _kinds(text: str) -> set[str]:
    """Columns a word may go to, by what it looks like."""
    if _TIME.match(text) or text.upper() in _NON_TIME:
        return {"time"}
    if _YEAR.match(text):
        return {"year", "club", "last", "first"}
    if text.isdigit() or text == "-":
        return _NUM_COLS | _TEXT_COLS
    return set(_TEXT_COLS)


def _assign(words: list[Word], cols: dict[str, float]) -> dict[str, list[Word]]:
    """Put each word in the nearest column that can hold it (a club word never
    lands in the birth-year column just because the club name is long)."""
    out: dict[str, list[Word]] = {k: [] for k in cols}
    for w in words:
        allowed = [c for c in cols if c in _kinds(w.text)] or list(cols)
        k = min(allowed, key=lambda c: abs(cols[c] - w.xc))
        out[k].append(w)
    return out


def _join(ws: list[Word]) -> str:
    # top line first, then right to left
    return " ".join(w.text for w in sorted(ws, key=lambda w: (round(w.top), -w.x0))).strip()


# ── line kinds ───────────────────────────────────────────────────

def _is_result_row(line: Line) -> bool:
    t = line.tokens
    return (len(t) >= 4 and (t[0].isdigit() or t[0] == "-")
            and any(_TIME.match(x) or x.upper() in _NON_TIME for x in t))


def _is_relay_team(line: Line) -> bool:
    return ("מקום" in line.tokens or "מיקום" in line.tokens) and any(_TIME.match(x) or x.upper() in _NON_TIME for x in line.tokens)


def _is_title(line: Line) -> bool:
    return bool(_TITLE.match(line.text)) and not any(_TIME.match(x) for x in line.tokens) \
        and bool(_HEB.search(line.text)) and not _YEAR.match(line.tokens[0])


def _has_digit(line: Line) -> bool:
    return any(ch.isdigit() for ch in line.text)


# ── main parser ──────────────────────────────────────────────────

def parse_pdf(data: bytes) -> ParsedCompetition:
    import pdfplumber

    comp = ParsedCompetition()
    state = _State()
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for pno, page in enumerate(pdf.pages):
            lines = _lines(page)
            for i, ln in enumerate(lines):
                nxt = lines[i + 1] if i + 1 < len(lines) else None
                _line(comp, state, ln, nxt, first=(pno == 0 and i == 0), head=(i <= 2))
        state.flush_team()
    for e in comp.events:
        for r in e.rows:
            r.pop("_cells", None)
            r.pop("_top", None)
    comp.events = [e for e in comp.events if e.rows]
    return comp


class _State:
    def __init__(self):
        self.ev: Optional[ParsedEvent] = None
        self.ind_cols: dict[str, float] = {}
        self.rel_cols: dict[str, float] = {}
        self.team: Optional[dict] = None
        self.pending: list[Word] = []          # wrapped text that belongs to the next row
        self.last: Optional[dict] = None        # last individual row, or last relay swimmer cells
        self.date_line = ""

    def flush_team(self):
        _flush(self.team, self.ev)
        self.team = None


def _attach(cells: dict[str, list[Word]], extra: list[Word], cols: dict[str, float]) -> None:
    for k, ws in _assign(extra, cols).items():
        if k in ("last", "first", "club"):
            cells.setdefault(k, []).extend(ws)


def _is_swimmer_line(ln: Line) -> bool:
    return any(_YEAR.match(x) for x in ln.tokens) and not any(_TIME.match(x) for x in ln.tokens)


def _line(comp: ParsedCompetition, st: _State, ln: Line, nxt: Optional[Line], first: bool, head: bool):
    txt = ln.text
    if first:
        comp.name = txt
        return
    if txt == comp.name or txt == "תוצאות" or txt.startswith("Powered"):
        return
    if head and txt == st.date_line:
        return                                                  # competition dates, repeated per page
    if head and st.ev is None and not comp.dates and _DATE.search(txt) and not _is_result_row(ln):
        comp.dates = sorted(set(_DATE.findall(txt)), key=lambda d: d[6:] + d[3:5] + d[:2])
        st.date_line = txt
        return
    toks = ln.tokens
    if ("מקום" in toks or "מיקום" in toks) and "תוצאה" in toks:                      # individual results header
        st.ind_cols = _columns(ln.words, _IND_COLS)
        return
    if "משפחה" in toks or "לידה" in toks or ("שם" in toks and "פרטי" in toks):   # relay header
        st.rel_cols.update(_columns(ln.words, _REL_COLS))
        return
    if re.fullmatch(r"((סה\"כ|כ\"הס|שם|שנת|תנש|'מ|מ'|\d+)\s*)+", txt) and not any(_YEAR.match(x) for x in toks):
        return                                                  # rest of the split relay header

    if _is_title(ln) and not _is_relay_team(ln) and not _is_swimmer_line(ln):
        st.flush_team()
        is_relay = bool(re.search(r"4\s*[xX]", txt)) or "שליחים" in txt
        cat = txt.split(" - ", 1)[1].strip() if " - " in txt else ""
        st.ev = ParsedEvent(title=txt, category=cat, is_relay=is_relay)
        comp.events.append(st.ev)
        st.last, st.pending = None, []
        return
    ev = st.ev
    if ev is None:
        return
    if _DATE.search(txt) and not _is_result_row(ln) and not _is_relay_team(ln):
        d = _DATE.search(txt).group(0)
        tm = re.search(r"\b\d{2}:\d{2}\b", txt)
        ev.race_date, ev.start_time = d, (f"{d} {tm.group(0)}:00" if tm else d)
        return

    wrapped = not _has_digit(ln)

    if ev.is_relay:
        if _is_relay_team(ln):
            st.flush_team()
            t = [x for x in toks if x not in ("מקום", "מיקום")]
            time_tok = next(x for x in t if _TIME.match(x) or x.upper() in _NON_TIME)
            nums = [x for x in t if x.isdigit()]
            club = " ".join(x for x in t if not x.isdigit() and x != time_tok and x != "-")
            # reading order: heat, lane, club, time, "מקום", place
            st.team = {"is_relay": True, "place": int(t[-1]) if t[-1].isdigit() else None,
                       "club": club, "result_time": time_tok,
                       "heat": int(nums[0]) if len(nums) >= 3 else 1,
                       "lane": int(nums[1]) if len(nums) >= 3 else 0,
                       "points": None, "team_points": None, "_swimmers": []}
            st.last, st.pending = None, []
            return
        if st.team is not None and _is_swimmer_line(ln) and st.rel_cols:
            cells = _assign(ln.words, st.rel_cols)
            cells["_top"] = ln.top
            if st.pending:
                _attach(cells, st.pending, st.rel_cols); st.pending = []
            st.team["_swimmers"].append(cells)
            st.last = cells
            return
        if st.team is not None and wrapped and st.rel_cols:
            _wrap(st, ln, nxt, st.rel_cols, _is_swimmer_line)
            return
        # a category line, e.g. "מאסטרס שליחות 120-159"
        st.flush_team()
        if ev.rows:
            st.ev = _sub_event(comp, ev, txt)
        else:
            ev.category = (ev.category + " " + txt).strip() if ev.category else txt
        return

    if _is_result_row(ln) and st.ind_cols:
        cells = _assign(ln.words, st.ind_cols)
        if st.pending:
            _attach(cells, st.pending, st.ind_cols); st.pending = []
        row = _ind_row(cells)
        if row:
            row["_cells"], row["_top"] = cells, ln.top
            ev.rows.append(row)
            st.last = row
        return
    if wrapped and st.ind_cols and (st.last is not None or (nxt is not None and _is_result_row(nxt))):
        _wrap(st, ln, nxt, st.ind_cols, _is_result_row)
        return
    # category line inside the event (masters age groups: "מאסטרס ג 21-29")
    if ev.rows:
        st.ev = _sub_event(comp, ev, txt)
    else:
        ev.category = (ev.category + " " + txt).strip() if ev.category else txt
    st.last = None


def _wrap(st: _State, ln: Line, nxt: Optional[Line], cols, is_row) -> None:
    """Text that wrapped out of a cell: give it to the nearer row (above or below)."""
    prev_top = None
    if st.last is not None:
        prev_top = st.last["_top"]
    next_top = nxt.top if (nxt is not None and is_row(nxt)) else None
    if next_top is not None and (prev_top is None or abs(next_top - ln.top) < abs(ln.top - prev_top)):
        st.pending.extend(ln.words)
        return
    if st.last is None:
        return
    target = st.last["_cells"] if "_cells" in st.last else st.last
    _attach(target, ln.words, cols)
    if "_cells" in st.last:
        _refresh_names(st.last)


def _sub_event(comp: ParsedCompetition, ev: ParsedEvent, category: str) -> ParsedEvent:
    """Masters PDFs list several age groups under one event title: each is its own race."""
    new = ParsedEvent(title=ev.title, category=category, race_date=ev.race_date,
                      start_time=ev.start_time, is_relay=ev.is_relay)
    comp.events.append(new)
    return new


def _refresh_names(row: dict) -> None:
    c = row["_cells"]
    row["name"] = " ".join(x for x in (_join(c.get("last", [])), _join(c.get("first", []))) if x)
    row["club"] = _join(c.get("club", [])) or row["club"]


def _ind_row(c: dict[str, list[Word]]) -> Optional[dict]:
    def one(k):
        return _join(c.get(k, []))
    time_s = one("time")
    if not time_s:
        return None
    place = one("place")
    year = one("year")
    pts = one("points")
    name = " ".join(x for x in (one("last"), one("first")) if x)
    return {"is_relay": False,
            "place": int(place) if place.isdigit() else None,
            "loglig_id": "", "name": name,
            "birth_year": int(year) if _YEAR.match(year) else None,
            "club": one("club"),
            "heat": int(one("heat")) if one("heat").isdigit() else 1,
            "lane": int(one("lane")) if one("lane").isdigit() else 0,
            "result_time": _norm_time(time_s),
            "points": int(pts) if pts.isdigit() else None, "team_points": None}


def _flush(team: Optional[dict], ev: Optional[ParsedEvent]) -> None:
    if team is None or ev is None:
        return
    names, years = [], []
    for cells in team.pop("_swimmers"):
        cells.pop("_top", None)
        names.append(" ".join(x for x in (_join(cells.get("last", [])), _join(cells.get("first", []))) if x))
        y = _join(cells.get("year", []))
        years.append(int(y) if _YEAR.match(y) else None)
    team.update(names=names, birth_years=years, loglig_ids=[""] * len(names),
                result_time=_norm_time(team["result_time"]))
    ev.rows.append(team)


def _norm_time(t: str) -> str:
    """'00:32.23' -> '32.23', '01:46.96' -> '1:46.96', 'NS' -> 'DNS'."""
    t = t.strip().upper()
    if re.search(r"\b(DQ|DSQ)\b", t):
        return "DQ"                                              # "6.5 SW / DQ": rule code + DQ
    if re.search(r"\bDNF\b", t):
        return "DNF"                                             # "10.2 DNF": rule code + DNF
    if t in ("NS",):
        return "DNS"
    m = re.fullmatch(r"(\d{1,2}):(\d{2})[.:](\d{1,2})", t)
    if m:
        mins, hund = int(m.group(1)), m.group(3).ljust(2, "0")
        if mins == 0 and int(m.group(2)) == 0 and int(hund) == 0:
            return "NT"                                          # 00:00.0 = no time recorded
        return f"{mins}:{m.group(2)}.{hund}" if mins else f"{int(m.group(2))}.{hund}"
    return t


# ── ParsedCompetition -> CompetitionDocument ─────────────────────

def build_document(source, ref, parsed: ParsedCompetition, registry):
    """ParsedCompetition -> the standard CompetitionDocument."""
    dates = [iso_date(d) for d in parsed.dates]
    if dates:
        ref.start_date, ref.end_date = dates[0], dates[-1] if len(dates) > 1 else None
    b = DocumentBuilder(source, ref, registry)
    for n, ev in enumerate(parsed.events, 1):
        distance, stroke, is_relay = parse_race_name(ev.title)
        is_relay = is_relay or ev.is_relay
        category = ev.category or ""
        # in a title "מעורב" is the medley stroke, not mixed gender. A gender word in
        # a relay title ("שליחים מיקס") wins: masters relay categories are unreliable
        # (loglig lists "מאסטרס נ 85-89" under a mixed relay).
        title_gender = parse_gender(ev.title.replace("מעורב", ""))
        gender = parse_gender(category)
        if gender == "?" or (is_relay and title_gender != "?"):
            gender = title_gender if title_gender != "?" else gender
        race = b.race(distance, stroke, gender, category, is_relay,
                      race_date=iso_date(ev.race_date) or (dates[0] if dates else None),
                      source_event_id=f"pdf{n}", start_time=ev.start_time,
                      **parse_age_category(category, ref.discipline, is_relay).as_race_fields())
        for row in ev.rows:
            add_row(b, race, row)
    doc = b.build()
    _relay_gender_from_swimmers(doc)
    return doc


def add_row(b: DocumentBuilder, race, row: dict, **more) -> None:
    """One parsed result row (from the PDF or from an HTML table) -> the builder."""
    common = dict(time=row["result_time"], place=row["place"], heat=row["heat"], lane=row["lane"],
                  points=row["points"], team_points=row["team_points"], **more)
    if row["is_relay"]:
        years = row.get("birth_years") or [None] * len(row["names"])
        b.relay(race, row["club"], list(zip(row["names"], years, row["loglig_ids"])), **common)
    else:
        b.result(race, row["name"], row["club"], birth_year=row["birth_year"],
                 swimmer_source_id=row["loglig_id"], **common)


def _relay_gender_from_swimmers(doc) -> None:
    """Masters relay titles often carry no gender ("מאסטרס שליחים 160-199").
    Infer it from the legs' individual races in the same meet: all women -> F,
    all men -> M. Left "?" when teams of both genders share the race."""
    race_gender = {r.id: r.gender for r in doc.races}
    sw_gender: dict[int, set] = {}
    for s in doc.individual_scores:
        g = race_gender.get(s.race_id)
        if g in ("M", "F"):
            sw_gender.setdefault(s.swimmer_id, set()).add(g)
    teams: dict[int, list] = {}
    for s in doc.relay_scores:
        teams.setdefault(s.race_id, []).append(s)
    for r in doc.races:
        if not r.is_relay or r.gender != "?" or r.id not in teams:
            continue
        found: set = set()
        for s in teams[r.id]:
            for sid in s.swimmer_ids:
                g = sw_gender.get(sid)
                if g and len(g) == 1:
                    found |= g
        if found == {"M"} or found == {"F"}:
            r.gender = found.pop()
        # both: masters "שליחים" races rank men's and women's teams together, so the
        # race stays "?"; a team's gender comes from its swimmers (swimmers.gender)
