import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from scripts import fetch_data


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(fetch_data.TZ)
        self.recent = self.now.strftime("%Y-%m-%d %H:%M:%S")
        self.row = {
            "art_code": "AN202612221832961057",
            "title": "Notice title",
            "display_time": self.recent,
            "notice_date": self.recent,
            "codes": [{"stock_code": "603183", "short_name": "Company"}],
        }

    def collect_announcements(self, pages):
        cached = {"id": "AN2", "title": "Cached notice", "time": self.recent[:16]}
        responses = [
            json.dumps({"data": {"list": page}}).encode() if isinstance(page, list) else page
            for page in pages
        ]
        with (
            patch.object(fetch_data, "http_get", side_effect=responses),
            patch.object(fetch_data, "load_json", return_value={"items": [cached]}),
            patch.object(fetch_data, "save_json") as save,
        ):
            fetch_data.update_ann()
            return save.call_args.args[1]

    def test_announcement_later_timeout_keeps_new_and_cached_rows(self):
        data = self.collect_announcements([[self.row], TimeoutError()])
        self.assertEqual(data["status"], "partial")
        self.assertEqual(len(data["items"]), 2)
        item = next(row for row in data["items"] if row["id"] == self.row["art_code"])
        self.assertEqual(item["title"], self.row["title"])
        self.assertEqual(
            item["url"],
            "https://data.eastmoney.com/notices/detail/603183/AN202612221832961057.html",
        )

    def test_announcement_repeated_page_is_partial(self):
        data = self.collect_announcements([[self.row], [self.row]])
        self.assertEqual(data["status"], "partial")
        self.assertEqual(len(data["items"]), 2)

    def test_announcement_retention_excludes_old_rows(self):
        old = (self.now - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")
        data = self.collect_announcements([[self.row], [{**self.row, "art_code": "AN3", "display_time": old}]])
        self.assertEqual(data["status"], "ok")
        self.assertNotIn("AN3", {row["id"] for row in data["items"]})

    def test_invalid_first_page_is_not_reported_as_success(self):
        with self.assertRaises(ValueError):
            self.collect_announcements([b'{"data":{}}'])

    def test_sina_keeps_fetched_page_when_later_page_fails(self):
        rows = [
            {"id": i, "rich_text": "News", "create_time": self.recent}
            for i in range(100)
        ]
        with (
            patch.object(fetch_data, "fetch_sina_page", side_effect=[rows, TimeoutError()]),
            patch.object(fetch_data, "COMMUNITY_FEEDS", ()),
            patch.object(fetch_data, "load_json", return_value={"items": []}),
            patch.object(fetch_data, "save_json") as save,
        ):
            fetch_data.update_sina()
        data = save.call_args.args[1]
        self.assertEqual(data["status"], "partial")
        self.assertEqual(len(data["items"]), 100)
