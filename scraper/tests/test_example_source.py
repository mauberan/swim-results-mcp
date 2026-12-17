"""The example source end to end, without a website or database. Copy this for a new source."""
import unittest

from models import CompetitionDocument, IdRegistry
from sources import SOURCES, get_source
from sources.base import check_document


class ExampleSourceTest(unittest.TestCase):
    def setUp(self):
        self.source = get_source("example")
        self.ref = self.source.list_competitions()[0]
        self.doc = self.source.parse(self.ref, self.source.fetch(self.ref), IdRegistry())

    def test_follows_the_rules(self):
        self.assertEqual(check_document(self.doc), [])

    def test_content(self):
        self.assertEqual(self.doc.competition.season, 2026)
        self.assertEqual(len(self.doc.races), 5)
        self.assertEqual(len(self.doc.swimmers), 6)          # each swimmer once
        relay = self.doc.relay_scores[0]
        names = {s.id: s.full_name for s in self.doc.swimmers}
        self.assertEqual([names[i] for i in relay.swimmer_ids],
                         ["Ada Example", "Dan Demo", "Finn Invented", "Cleo Placeholder"])

    def test_seasons(self):
        self.assertEqual(self.source.list_competitions([2020]), [])
        self.assertEqual(self.source.season_of("2025-09-01"), 2026)
        self.assertEqual(self.source.season_of("2026-08-31"), 2026)

    def test_json_round_trip(self):
        import json
        self.assertEqual(CompetitionDocument.from_dict(json.loads(self.doc.to_json())), self.doc)

    def test_check_finds_mistakes(self):
        self.doc.races[0].stroke = "crawl"
        self.doc.individual_scores[0].result_time = "28,91"
        self.assertEqual(len(check_document(self.doc)), 2)

    def test_every_source_loads(self):
        for key in SOURCES:
            self.assertEqual(get_source(key).key, key)


if __name__ == "__main__":
    unittest.main()
