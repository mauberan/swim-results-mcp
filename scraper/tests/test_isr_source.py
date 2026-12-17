"""The Israeli source, with invented swimmers and pages."""
import unittest
from unittest import mock

from bs4 import BeautifulSoup

from models import IdRegistry
from sources import get_source
from sources.base import CompetitionRef, check_document
from sources.isr import classify, pdf_results, site
from sources.isr.html_results import _parse_html_table

HEB = pdf_results._HEB


class ClassifyTest(unittest.TestCase):
    def test_gender(self):
        for text, want in [("בנות 12", "F"), ("בנים 12", "M"), ("מאסטרס נ 25-29", "F"),
                           ("מיקס", "MIX"), ("women", "F"), ("men", "M"), ("12-13", "?")]:
            self.assertEqual(classify.parse_gender(text), want, text)

    def test_ages(self):
        a = classify.parse_age_category("מאסטרס נ 25-29", "masters")
        self.assertEqual((a.kind, a.age_min, a.age_max), ("age", 25, 29))
        a = classify.parse_age_category("מאסטרס 120-159", "masters", is_relay=True)
        self.assertEqual((a.kind, a.age_min, a.age_max), ("sum", 120, 159))
        self.assertEqual(classify.parse_age_category("ילידי 2012").birth_year_min, 2012)
        self.assertEqual(classify.parse_age_category("נשים").kind, "open")

    def test_league_and_course(self):
        self.assertEqual(classify.guess_league("0", "אליפות נוער ובוגרים", "swimming", {})[0], "youth_senior")
        self.assertEqual(classify.guess_league("0", "ליגת צעירים ונוער", "swimming", {})[0], "mixed")
        self.assertEqual(classify.guess_pool_course("0", "אליפות חורף", "swimming", {}), ("SC", "name"))
        self.assertEqual(classify.guess_pool_course("0", "סיבוב ליגה", "swimming", {}), (None, "none"))
        self.assertEqual(classify.guess_pool_course("7", "סיבוב ליגה", "swimming", {"7": "LC"}), ("LC", "override"))

    def test_dates(self):
        self.assertEqual(classify.list_date_range("23-27.12.2025"), ("2025-12-23", "2025-12-27"))
        self.assertEqual(classify.list_date_range("31.1-1.2.2025"), ("2025-01-31", "2025-02-01"))
        self.assertEqual(classify.list_date_range("3.4.2024"), ("2024-04-03", None))


class SiteTest(unittest.TestCase):
    def test_race_name(self):
        self.assertEqual(site.parse_race_name("100 מעורב אישי"), (100, "IM", False))
        self.assertEqual(site.parse_race_name("4X50 מעורב שליחים"), (50, "MEDLEY", True))

    def test_competition_list(self):
        html = """<table><tr class="row"><td class="c-date">3.4.2024</td>
                  <td class="c-name"><a href="comp.asp?compID=99">אליפות חורף לנוער</a></td></tr></table>"""
        ref, = site.parse_competition_list(BeautifulSoup(html, "lxml"), "swimming")
        self.assertEqual((ref.source_id, ref.start_date, ref.league, ref.pool_course),
                         ("99", "2024-04-03", "youth_senior", "SC"))

    def test_result_table(self):
        heads = ["מקום", "שם", "שנת לידה", "מועדון", "מקצה", "מסלול", "תוצאה", "ניקוד"]
        cells = ["1", '<a href="/Players/Details/5">דנה דוגמה</a>', "2013", "מועדון לדוגמה", "2", "4", "00:31.20", "300"]
        html = ("<table class='res-table'><thead><tr>" + "".join(f"<th>{h}</th>" for h in heads) +
                "</tr></thead><tbody><tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr></tbody></table>")
        row, = _parse_html_table(BeautifulSoup(html, "lxml"))
        self.assertEqual((row["name"], row["loglig_id"], row["birth_year"], row["lane"]), ("דנה דוגמה", "5", 2013, 4))


class HtmlTest(unittest.TestCase):
    """--via html: race list page, then one page per race."""

    def test_race_pages(self):
        race_list = """<select id="DateSelectionFilter"><option value="18/04/2026"></option></select>
            <table class="res-table"><tbody>
            <tr><td>1</td><td>4X50 חופשי שליחים</td><td>מיקס</td><td></td><td>18/04/2026 09:00:00</td>
                <td><a href="/LeagueTable/AthleticsDisciplineResults/77">תוצאות</a></td></tr></tbody></table>"""
        legs = "".join(f'<a href="/Players/Details/{i}">שחיין {i},</a>' for i in range(1, 5))
        race_page = ("<h2>תחרות לדוגמה - 18/04/2026</h2><table class='res-table'><thead><tr>" +
                     "".join(f"<th>{h}</th>" for h in ("מקום", "שחיינים", "מועדון", "מקצה", "מסלול", "תוצאה", "ניקוד")) +
                     f"</tr></thead><tbody><tr><td>1</td><td>{legs}</td><td>כוכבים</td><td>1</td><td>4</td>"
                     "<td>2:01.50</td><td>10</td></tr></tbody></table>")
        ref = CompetitionRef(source_id="1", name="תחרות לדוגמה", results_ref="2",
                             extra={"loglig_url": "https://example.org"})
        from sources.isr.html_results import parse_competition
        with mock.patch("http_client.get_text", side_effect=[race_list, race_page]):
            races = site.fetch_race_list(ref)
            doc = parse_competition(get_source("isr"), ref, races, IdRegistry())
        self.assertEqual(check_document(doc), [])
        self.assertEqual(doc.competition.start_date, "2026-04-18")
        relay, = doc.relay_scores
        self.assertEqual((len(relay.swimmer_ids), relay.result_time, doc.races[0].gender), (4, "2:01.50", "MIX"))
        self.assertEqual(doc.swimmers[0].source_id, "1")


# ── a fake results PDF ───────────────────────────────────────────
# Hebrew is stored in visual order: every word reversed, the line laid out right to left.

def line(top, *cells):
    """cells: (x of the right edge, text), as drawn on the page."""
    words = []
    for x, text in cells:
        for w in text.split():
            width = 5 * len(w)
            words.append({"text": w[::-1] if HEB.search(w) else w, "x0": x - width, "x1": x, "top": top})
            x -= width + 4
    return words


class FakePdf:
    def __init__(self, *lines):
        page = mock.Mock()
        page.extract_words = lambda **kw: [w for ln in lines for w in ln]
        self.pages = [page]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


PDF = FakePdf(
    line(10, (500, "תחרות לדוגמה")),
    line(20, (500, "18/04/2026")),
    line(40, (500, "50 חופשי - בנות 12")),
    line(50, (500, "18/04/2026 09:00")),
    line(60, (550, "מקום"), (510, "מקצה"), (470, "מסלול"), (420, "משפחה"), (370, "פרטי"),
         (320, "לידה"), (270, "מועדון"), (150, "תוצאה"), (90, "ניקוד")),
    line(70, (545, "1"), (500, "1"), (460, "4"), (420, "דוגמה"), (370, "דנה"),
         (320, "2014"), (270, "כוכבים"), (150, "00:31.20"), (90, "300")),
    line(80, (545, "-"), (500, "1"), (460, "5"), (420, "בדיקה"), (370, "נועה"),
         (320, "2014"), (270, "כוכבים"), (150, "NS"), (90, "0")),
)


class PdfTest(unittest.TestCase):
    def test_parse_and_build(self):
        source = get_source("isr")
        ref = CompetitionRef(source_id="1", name="תחרות לדוגמה", results_ref="2")
        with mock.patch("pdfplumber.open", return_value=PDF):
            parsed = pdf_results.parse_pdf(b"%PDF")
        doc = pdf_results.build_document(source, ref, parsed, IdRegistry())
        self.assertEqual(check_document(doc), [])
        self.assertEqual((doc.competition.start_date, doc.competition.season), ("2026-04-18", 2026))
        race, = doc.races
        self.assertEqual((race.distance, race.stroke, race.gender, race.age_min), (50, "FREE", "F", 12))
        first, second = doc.individual_scores
        self.assertEqual((first.place, first.lane, first.result_time, first.points), (1, 4, "31.20", 300))
        self.assertEqual(second.result_time, "DNS")
        self.assertEqual([(s.full_name, s.birth_year) for s in doc.swimmers],
                         [("דוגמה דנה", 2014), ("בדיקה נועה", 2014)])

    def test_times(self):
        for raw, want in [("00:32.23", "32.23"), ("01:46.96", "1:46.96"), ("NS", "DNS"),
                          ("6.5 SW / DQ", "DQ"), ("00:00.0", "NT")]:
            self.assertEqual(pdf_results._norm_time(raw), want)


if __name__ == "__main__":
    unittest.main()
