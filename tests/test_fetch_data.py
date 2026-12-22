import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import call, patch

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
            patch.object(fetch_data.time, "sleep"),
        ):
            fetch_data.update_sina()
        data = save.call_args.args[1]
        self.assertEqual(data["status"], "partial")
        self.assertEqual(len(data["items"]), 100)

    def test_sina_retries_a_failed_page_before_marking_partial(self):
        rows = [{"id": 1, "rich_text": "Recovered", "create_time": self.recent}]
        with (
            patch.object(fetch_data, "fetch_sina_page", side_effect=[TimeoutError(), rows]) as fetch_page,
            patch.object(fetch_data, "COMMUNITY_FEEDS", ()),
            patch.object(fetch_data, "load_json", return_value={"items": []}),
            patch.object(fetch_data, "save_json") as save,
            patch.object(fetch_data.time, "sleep"),
        ):
            fetch_data.update_sina()
        data = save.call_args.args[1]
        self.assertEqual(data["status"], "ok")
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(fetch_page.call_count, 2)

    def test_sina_backfill_keeps_seven_days_and_drops_older_rows(self):
        six_days_ago = (self.now - timedelta(days=6)).strftime("%Y-%m-%d %H:%M:%S")
        eight_days_ago = (self.now - timedelta(days=8)).strftime("%Y-%m-%d %H:%M:%S")
        rows = [
            {"id": "six-days", "rich_text": "Within retention", "create_time": six_days_ago},
            {"id": "eight-days", "rich_text": "Expired", "create_time": eight_days_ago},
        ]
        with (
            patch.object(fetch_data, "fetch_sina_page", return_value=rows),
            patch.object(fetch_data, "COMMUNITY_FEEDS", ()),
            patch.object(fetch_data, "load_json", return_value={"items": []}),
            patch.object(fetch_data, "save_json") as save,
        ):
            fetch_data.update_sina(backfill_days=7)
        data = save.call_args.args[1]
        self.assertEqual(data["retention_days"], 7)
        self.assertEqual([item["id"] for item in data["items"]], ["six-days"])

    def test_sina_backfill_rejects_more_than_retention_window(self):
        with self.assertRaises(ValueError):
            fetch_data.update_sina(backfill_days=8)

    def test_sina_backfill_uses_id_cursor_for_older_pages(self):
        page_one = [
            {"id": i, "rich_text": "Recent", "create_time": self.recent}
            for i in range(200, 100, -1)
        ]
        six_days_ago = (self.now - timedelta(days=6)).strftime("%Y-%m-%d %H:%M:%S")
        page_two = [
            {"id": i, "rich_text": "Older", "create_time": six_days_ago}
            for i in range(100, 0, -1)
        ]
        eight_days_ago = (self.now - timedelta(days=8)).strftime("%Y-%m-%d %H:%M:%S")
        page_three = [{"id": 0, "rich_text": "Expired", "create_time": eight_days_ago}]
        with (
            patch.object(
                fetch_data,
                "fetch_sina_page",
                side_effect=[page_one, page_two, page_three],
            ) as fetch_page,
            patch.object(fetch_data, "COMMUNITY_FEEDS", ()),
            patch.object(fetch_data, "load_json", return_value={"items": []}),
            patch.object(fetch_data, "save_json") as save,
        ):
            fetch_data.update_sina(backfill_days=7)
        fetch_page.assert_has_calls(
            [call(1, before_id=None), call(1, before_id=101), call(1, before_id=1)]
        )
        data = save.call_args.args[1]
        self.assertEqual(len(data["items"]), 200)
