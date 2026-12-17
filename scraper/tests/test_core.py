import unittest
from unittest import mock

import requests

import http_client
from pipeline import parse_seasons
from sources import get_source
from utils.time_utils import is_non_time, time_str_to_ms


class TimeTest(unittest.TestCase):
    def test_to_ms(self):
        self.assertEqual(time_str_to_ms("32.23"), 32230)      # 32.23 * 1000 is 32229.999... as a float
        self.assertEqual(time_str_to_ms("1:05.43"), 65430)
        self.assertIsNone(time_str_to_ms("DQ"))
        self.assertEqual(is_non_time("DQ"), (True, False))


class SeasonTest(unittest.TestCase):
    def test_parse(self):
        src = get_source("example")
        self.assertEqual(parse_seasons("2024-2026", src), [2024, 2025, 2026])
        self.assertEqual(parse_seasons("2025,2027", src), [2025, 2027])
        self.assertIsNone(parse_seasons("all", src))
        self.assertEqual(len(parse_seasons(None, src)), 5)


class PolitenessTest(unittest.TestCase):
    def test_waits_then_stops_when_refused(self):
        refused = requests.Response()
        refused.status_code = 429
        with mock.patch.object(http_client.SESSION, "get", return_value=refused) as get, \
                mock.patch.object(http_client.time, "sleep") as sleep:
            with self.assertRaises(http_client.RateLimited):
                http_client.get("https://example.org/x")
        self.assertEqual(get.call_count, http_client.MAX_RETRIES + 1)
        self.assertGreater(sum(c.args[0] for c in sleep.call_args_list), 600)

    def test_does_not_pretend_to_be_a_browser(self):
        self.assertNotIn("Mozilla", http_client.SESSION.headers["User-Agent"])


if __name__ == "__main__":
    unittest.main()
