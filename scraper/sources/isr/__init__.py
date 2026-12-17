"""Israel: competitions from isr.org.il, results from loglig.com."""
from __future__ import annotations

from sources.base import Source
from sources.isr import site
from sources.isr.classify import reclassify


class IsrSource(Source):
    key = "isr"
    name = "Israel Swimming Association"
    country = "Israel"
    language = "Hebrew"
    home_url = "https://isr.org.il"
    season_start_month = 9
    notes = (
        "Names of swimmers, clubs and competitions are in Hebrew: search with Hebrew text. "
        "Leagues: masters, young (צעירים, גילאי 8-11), youth_senior (נוער ובוגרים), mixed (both), "
        "open (פתוחה), unknown. Category examples: 'בנים 12', 'מאסטרס נ 25-29'. "
        "Gender words: בנים/נערים/גברים = male, בנות/נערות/נשים = female, מעורב/מיקס = mixed. "
        "Masters relays often rank men's and women's teams in one race, so the race gender is '?'."
    )

    def __init__(self):
        self.disciplines, self.mode, self.via, self.splits = ["swimming", "masters"], "all", "pdf", False
        self._pw = self._page = None

    def add_arguments(self, ap):
        ap.add_argument("--disciplines", default=",".join(self.disciplines),
                        help=f"comma list of {','.join(site.DISCIPLINES)} (default %(default)s)")
        ap.add_argument("--mode", choices=list(site.MODES), default="all", help="all events or main events only")
        ap.add_argument("--via", choices=("pdf", "html"), default="pdf",
                        help="pdf: one results PDF per meet (default); html: one page per race (~80 requests per meet)")
        ap.add_argument("--splits", action="store_true",
                        help="with --via html: also splits and reaction times (one more request per race)")

    def configure(self, args):
        self.disciplines = [d.strip() for d in args.disciplines.split(",") if d.strip()]
        bad = [d for d in self.disciplines if d not in site.DISCIPLINES]
        if bad:
            raise ValueError(f"unknown discipline(s) {bad}; choose from {list(site.DISCIPLINES)}")
        if args.splits and args.via != "html":
            raise ValueError("--splits needs --via html: the PDFs have no splits")
        self.mode, self.via, self.splits = args.mode, args.via, args.splits

    def list_competitions(self, seasons=None):
        return site.list_competitions(self.disciplines, seasons, self.mode)

    def fetch(self, ref):
        if not site.resolve(ref):
            return None
        return site.fetch_results_pdf(ref) if self.via == "pdf" else site.fetch_race_list(ref)

    def parse(self, ref, raw, registry):
        if self.via == "pdf":
            from sources.isr.pdf_results import build_document, parse_pdf
            return build_document(self, ref, parse_pdf(raw), registry)
        from sources.isr.html_results import open_page, parse_competition
        if self.splits and self._page is None:
            self._pw, self._page = open_page()
        return parse_competition(self, ref, raw, registry, self._page)

    def reclassify(self, doc):
        reclassify(doc.competition, doc.races)

    def close(self):
        if self._pw:
            self._pw.stop()
            self._pw = self._page = None
