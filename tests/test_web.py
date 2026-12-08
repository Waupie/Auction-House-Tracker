import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from fastapi import HTTPException

from app import web
from app.config import PVP_ALLIANCE_AUCTION_HOUSE_ID


class SearchRouteTests(unittest.TestCase):
    class Cursor:
        def __init__(self, connection):
            self.connection = connection
            self.results = []

        def executemany(self, _statement, _rows):
            pass

        def execute(self, statement, _params):
            self.connection.statements.append((statement, _params))
            if "percentile_cont" in statement:
                self.results = [
                    (
                        100,
                        "Whimsyfin",
                        "Morning (06-11 UTC)",
                        6000.0,
                        21,
                        7,
                        "Evening (18-23 UTC)",
                        7000.0,
                        21,
                        7,
                        16.67,
                    )
                ]
            elif "forever_item_categories" in statement:
                self.results = [
                    (
                        "Cloth",
                        100,
                        "Bolt of Cloth",
                        5250,
                        120,
                        6,
                        0,
                        datetime(2025, 1, 1, tzinfo=timezone.utc),
                    ),
                    (
                        "Cooking",
                        200,
                        "Cooking Herb",
                        5400,
                        80,
                        3,
                        2,
                        datetime(2025, 1, 1, tzinfo=timezone.utc),
                    ),
                ]
            elif "forever_market_value_history" in statement:
                self.results = [
                    (
                        datetime(2025, 1, 1, tzinfo=timezone.utc),
                        1_234_000,
                        2,
                    )
                ]
            elif "forever_item_price_history" in statement:
                self.results = [
                    (
                        100,
                        1,
                        PVP_ALLIANCE_AUCTION_HOUSE_ID,
                        "Alliance",
                        datetime(2025, 1, 1, tzinfo=timezone.utc),
                        300,
                        2,
                        3,
                    )
                ]
            else:
                self.results = [
                    (
                        100,
                        1,
                        PVP_ALLIANCE_AUCTION_HOUSE_ID,
                        "Alliance",
                        "auction",
                        3,
                        900,
                        300,
                        "LONG",
                        datetime(2025, 1, 1, tzinfo=timezone.utc),
                    )
                ]

        def fetchall(self):
            return self.results

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class Connection:
        def __init__(self):
            self.statements = []

        def cursor(self):
            return SearchRouteTests.Cursor(self)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    @patch("app.web._connect", return_value=Connection())
    @patch("app.web.search_items", return_value=[{"item_id": 100, "name": "Whimsyfin"}])
    @patch(
        "app.web.item_icon_url",
        return_value="https://render.worldofwarcraft.com/eu/icons/56/item.jpg",
    )
    @patch("app.web.get_access_token", return_value="token")
    @patch("app.web.create_http_session", return_value=Session())
    @patch("app.web._settings", return_value=object())
    def test_returns_matching_listings_for_item_search(
        self, _settings, _session, _token, _items, _icon, _connect
    ):
        result = web.search("Whimsyfin")

        self.assertEqual(result["query"], "Whimsyfin")
        self.assertEqual(
            result["items"],
            [
                {
                    "item_id": 100,
                    "name": "Whimsyfin",
                    "image_url": "https://render.worldofwarcraft.com/eu/icons/56/item.jpg",
                    "listings": [
                        {
                            "ruleset_id": 1,
                            "auction_house_id": PVP_ALLIANCE_AUCTION_HOUSE_ID,
                            "auction_house_name": "Alliance",
                            "listing_type": "auction",
                            "quantity": 3,
                            "buyout_copper": 900,
                            "unit_price_copper": 300,
                            "time_left": "LONG",
                            "captured_at": "2025-01-01T00:00:00+00:00",
                        }
                    ],
                    "history": [
                        {
                            "ruleset_id": 1,
                            "auction_house_id": PVP_ALLIANCE_AUCTION_HOUSE_ID,
                            "auction_house_name": "Alliance",
                            "captured_at": "2025-01-01T00:00:00+00:00",
                            "min_unit_price_copper": 300,
                            "listing_count": 2,
                            "quantity_available": 3,
                        }
                    ],
                }
            ],
        )
        current_query, current_params = _connect.return_value.statements[0]
        history_query, history_params = _connect.return_value.statements[1]
        self.assertIn("DISTINCT ON (item_id)", current_query)
        self.assertEqual(
            current_params,
            ([100], 1, PVP_ALLIANCE_AUCTION_HOUSE_ID, "Alliance%"),
        )
        self.assertIn("auction_house_name ILIKE", history_query)
        self.assertIn("captured_at >= NOW()", history_query)
        self.assertEqual(
            history_params,
            ([100], 1, PVP_ALLIANCE_AUCTION_HOUSE_ID, "Alliance%", 7),
        )

    @patch("app.web._connect", return_value=Connection())
    @patch("app.web._settings", return_value=object())
    def test_insights_reports_price_patterns_with_minimum_history(
        self, _settings, _connect
    ):
        result = web.insights()

        self.assertEqual(result["minimum_history_days"], 5)
        self.assertEqual(result["minimum_period_days"], 3)
        self.assertEqual(result["minimum_price_gap_percent"], 10)
        self.assertEqual(result["minimum_item_price_copper"], 5000)
        self.assertEqual(result["patterns"][0]["item_name"], "Whimsyfin")
        self.assertEqual(result["patterns"][0]["gap_percent"], 16.67)
        query, params = _connect.return_value.statements[0]
        self.assertIn("MAX(captured_at) - MIN(captured_at)", query)
        self.assertIn("percentile_cont(0.5)", query)
        self.assertIn("AND cheapest.median_price > %s", query)
        self.assertEqual(params[-5:], (5, 5, 3, 5000, 10))

    @patch("app.web._connect", return_value=Connection())
    @patch("app.web._settings", return_value=object())
    def test_history_route_uses_all_saved_points_only_when_requested(
        self, _settings, _connect
    ):
        result = web.history(100, history_range="all")

        self.assertEqual(result["item_id"], 100)
        history_query, history_params = _connect.return_value.statements[0]
        self.assertNotIn("captured_at >= NOW()", history_query)
        self.assertEqual(
            history_params,
            ([100], 1, PVP_ALLIANCE_AUCTION_HOUSE_ID, "Alliance%"),
        )

    @patch("app.web._connect", return_value=Connection())
    @patch("app.web._settings", return_value=object())
    def test_history_route_rejects_unsupported_ranges(self, _settings, _connect):
        with self.assertRaises(HTTPException) as raised:
            web.history(100, history_range="2y")

        self.assertEqual(raised.exception.status_code, 422)
        _connect.assert_not_called()

    def test_rejects_queries_with_fewer_than_two_non_space_characters(self):
        with self.assertRaises(HTTPException) as raised:
            web.search("  ")

        self.assertEqual(raised.exception.status_code, 422)

    @patch("app.web._connect", return_value=Connection())
    @patch("app.web._settings", return_value=object())
    def test_category_heatmap_returns_categories_and_pending_lookup_count(
        self, _settings, connect
    ):
        result = web.category_heatmap(
            metric="price", show_uncategorized=False
        )

        self.assertEqual(result["metric"], "price")
        self.assertEqual(result["metric_label"], "Lowest unit price")
        self.assertEqual(result["minimum_unit_price_copper"], 5000)
        self.assertFalse(result["show_uncategorized"])
        self.assertEqual(result["pending_item_count"], 2)
        self.assertEqual(result["categories"][0]["name"], "Cloth")
        self.assertEqual(
            result["categories"][0]["lowest_unit_price_copper"], 5250
        )
        self.assertEqual(result["categories"][0]["quantity"], 120)
        self.assertEqual(result["categories"][0]["listing_count"], 6)
        self.assertEqual(
            result["categories"][0]["items"][0]["name"], "Bolt of Cloth"
        )
        query, params = connect.return_value.statements[0]
        self.assertIn("forever_item_categories", query)
        self.assertIn("categories.item_class_name", query)
        self.assertIn("HAVING MIN(listings.unit_price_copper)", query)
        self.assertIn("OR COALESCE(", query)
        self.assertEqual(
            params,
            ("eu", 1, PVP_ALLIANCE_AUCTION_HOUSE_ID, "Alliance%", False, 5000),
        )

    @patch("app.web._connect", return_value=Connection())
    @patch("app.web._settings", return_value=object())
    def test_category_heatmap_can_include_uncategorized_items(
        self, _settings, connect
    ):
        result = web.category_heatmap(
            metric="price", show_uncategorized=True
        )

        self.assertTrue(result["show_uncategorized"])
        _query, params = connect.return_value.statements[0]
        self.assertEqual(params[-2:], (True, 5000))

    def test_category_heatmap_rejects_unknown_metric(self):
        with self.assertRaises(HTTPException) as raised:
            web.category_heatmap(metric="average")

        self.assertEqual(raised.exception.status_code, 422)

    @patch("app.web._connect", return_value=Connection())
    @patch("app.web._settings", return_value=object())
    def test_market_history_returns_estimated_inventory_value_for_range(
        self, _settings, connect
    ):
        result = web.market_history(history_range="7d")

        self.assertEqual(result["range"], "7d")
        self.assertEqual(
            result["history"],
            [
                {
                    "captured_at": "2025-01-01T00:00:00+00:00",
                    "estimated_value_copper": 1_234_000,
                    "item_count": 2,
                }
            ],
        )
        query, params = connect.return_value.statements[0]
        self.assertIn("forever_market_value_history", query)
        self.assertNotIn("SUM(", query)
        self.assertEqual(
            params,
            ("eu", 1, PVP_ALLIANCE_AUCTION_HOUSE_ID, "Alliance%", 7),
        )

    def test_market_history_rejects_unknown_range(self):
        with self.assertRaises(HTTPException) as raised:
            web.market_history(history_range="2y")

        self.assertEqual(raised.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
