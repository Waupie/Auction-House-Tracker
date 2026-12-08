import unittest
from datetime import datetime, timezone
from unittest.mock import call, patch

from app import collector
from app.blizzard import (
    auction_houses,
    auction_house_path,
    item_category,
    item_icon_url,
    item_search_results,
    rulesets,
    search_items,
)
from app.database import (
    _item_price_history_rows,
    auction_count,
    backfill_market_value_history,
    backfill_price_history,
    normalized_listing_rows,
    pending_item_category_ids,
    save_item_category,
    save_snapshot,
)


class IndexTests(unittest.TestCase):
    def test_extracts_ruleset_and_house_ids(self):
        self.assertEqual(
            rulesets({"rulesets": [{"id": 1}, {"id": "2"}]}),
            [(1, {"id": 1}), (2, {"id": "2"})],
        )
        self.assertEqual(
            auction_houses({"auctions": [{"id": 8, "name": "Alliance"}]}),
            [(8, {"id": 8, "name": "Alliance"})],
        )

    def test_rejects_missing_or_invalid_index_entries(self):
        with self.assertRaises(ValueError):
            rulesets({})
        with self.assertRaises(ValueError):
            auction_houses({"auctions": [{"id": "bad"}]})
        with self.assertRaises(ValueError):
            rulesets({"rulesets": []})

    def test_builds_ruleset_auction_paths(self):
        self.assertEqual(
            auction_house_path(1),
            "/data/wow/ruleset/1/auctions/",
        )
        self.assertEqual(
            auction_house_path(1, 8),
            "/data/wow/ruleset/1/auctions/8",
        )
        self.assertEqual(
            auction_house_path(1, 8, commodities=True),
            "/data/wow/ruleset/1/auctions/8/commodities",
        )


class AuctionPayloadTests(unittest.TestCase):
    def test_counts_auctions_and_accepts_empty_house(self):
        self.assertEqual(auction_count({"auctions": [{"id": 1}]}), 1)
        self.assertEqual(auction_count({}), 0)

    def test_rejects_invalid_auction_list(self):
        with self.assertRaises(ValueError):
            auction_count({"auctions": {}})

    def test_normalizes_auction_and_commodity_prices(self):
        rows = normalized_listing_rows(
            {
                "auctions": [
                    {
                        "id": 42,
                        "item": {"id": 100},
                        "quantity": 3,
                        "buyout": 10001,
                        "bid": 9000,
                        "time_left": "LONG",
                    }
                ]
            },
            {
                "auctions": [
                    {
                        "id": 51,
                        "item": {"id": 200},
                        "quantity": 4,
                        "unit_price": 125,
                    }
                ]
            },
        )

        self.assertEqual(rows[0][:8], ("auction", "42", 100, 3, 10001, 9000, 3333, "LONG"))
        self.assertEqual(rows[1][:8], ("commodity", "51", 200, 4, 500, None, 125, None))

    def test_rejects_malformed_listing(self):
        with self.assertRaises(ValueError):
            normalized_listing_rows(
                {"auctions": [{"id": 1, "item": {"id": 2}, "quantity": 0}]},
                {},
            )

    def test_builds_lowest_price_history_per_item(self):
        listings = normalized_listing_rows(
            {
                "auctions": [
                    {"id": 1, "item": {"id": 100}, "quantity": 2, "buyout": 600},
                    {"id": 2, "item": {"id": 100}, "quantity": 1, "buyout": 250},
                ]
            },
            {
                "auctions": [
                    {"id": 3, "item": {"id": 200}, "quantity": 4, "unit_price": 50}
                ]
            },
        )

        history = _item_price_history_rows(
            15,
            "eu",
            1,
            8,
            "Alliance",
            datetime(2025, 1, 1, tzinfo=timezone.utc),
            listings,
        )

        self.assertEqual(
            history,
            [
                (15, "eu", 1, 8, "Alliance", 100, datetime(2025, 1, 1, tzinfo=timezone.utc), 250, 2, 3),
                (15, "eu", 1, 8, "Alliance", 200, datetime(2025, 1, 1, tzinfo=timezone.utc), 50, 1, 4),
            ],
        )

    def test_parses_localized_item_search_results_and_removes_duplicates(self):
        self.assertEqual(
            item_search_results(
                {
                    "results": [
                        {"data": {"id": 100, "name": {"en_GB": "Whimsyfin"}}},
                        {"data": {"id": 100, "name": {"en_GB": "Whimsyfin"}}},
                    ]
                }
            ),
            [{"item_id": 100, "name": "Whimsyfin"}],
        )

    def test_search_items_uses_forever_static_namespace(self):
        class Response:
            def raise_for_status(self):
                pass

            def json(self):
                return {"results": [{"data": {"id": 100, "name": "Whimsyfin"}}]}

        class Session:
            def get(self, *args, **kwargs):
                self.args = args
                self.kwargs = kwargs
                return Response()

        session = Session()

        result = search_items(session, "Whimsyfin", "token")

        self.assertEqual(result, [{"item_id": 100, "name": "Whimsyfin"}])
        self.assertEqual(
            session.kwargs["params"],
            {
                "namespace": "static-forever-eu",
                "name.en_GB": "Whimsyfin",
                "_page": 1,
            },
        )

    def test_fetches_item_icon_from_forever_static_namespace(self):
        class Response:
            def raise_for_status(self):
                pass

            def json(self):
                return {
                    "assets": [
                        {
                            "key": "icon",
                            "value": "https://render.worldofwarcraft.com/eu/icons/56/item.jpg",
                        }
                    ]
                }

        class Session:
            def get(self, *args, **kwargs):
                self.args = args
                self.kwargs = kwargs
                return Response()

        session = Session()

        self.assertEqual(
            item_icon_url(session, 100, "token"),
            "https://render.worldofwarcraft.com/eu/icons/56/item.jpg",
        )
        self.assertEqual(
            session.args,
            ("https://eu.api.blizzard.com/data/wow/media/item/100",),
        )
        self.assertEqual(
            session.kwargs["params"], {"namespace": "static-forever-eu"}
        )

    def test_fetches_item_category_from_forever_static_namespace(self):
        class Response:
            def raise_for_status(self):
                pass

            def json(self):
                return {
                    "name": {"en_GB": "Bolt of Cloth"},
                    "item_class": {
                        "id": 7,
                        "name": {"en_GB": "Trade Goods"},
                    },
                    "item_subclass": {
                        "id": 4,
                        "name": {"en_GB": "Cloth"},
                    },
                }

        class Session:
            def get(self, *args, **kwargs):
                self.args = args
                self.kwargs = kwargs
                return Response()

        session = Session()

        self.assertEqual(
            item_category(session, 100, "token"),
            {
                "item_name": "Bolt of Cloth",
                "item_class_id": 7,
                "item_class_name": "Trade Goods",
                "item_subclass_id": 4,
                "item_subclass_name": "Cloth",
                "category_name": "Cloth",
            },
        )
        self.assertEqual(
            session.args,
            ("https://eu.api.blizzard.com/data/wow/item/100",),
        )
        self.assertEqual(
            session.kwargs["params"],
            {"namespace": "static-forever-eu", "locale": "en_GB"},
        )

    def test_uses_item_class_when_subclass_is_missing(self):
        class Response:
            def raise_for_status(self):
                pass

            def json(self):
                return {
                    "name": {"en_GB": "Unknown Item"},
                    "item_class": {
                        "id": 7,
                        "name": {"en_GB": "Trade Goods"},
                    },
                }

        class Session:
            def get(self, *_args, **_kwargs):
                return Response()

        result = item_category(Session(), 100, "token")

        self.assertEqual(result["item_name"], "Unknown Item")
        self.assertEqual(result["category_name"], "Trade Goods")

    def test_item_icon_url_returns_none_when_media_has_no_icon(self):
        class Response:
            def raise_for_status(self):
                pass

            def json(self):
                return {"assets": []}

        class Session:
            def get(self, *_args, **_kwargs):
                return Response()

        self.assertIsNone(item_icon_url(Session(), 100, "token"))


class SnapshotPersistenceTests(unittest.TestCase):
    class Cursor:
        def __init__(self):
            self.statements = []
            self.batches = []

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, statement, params=None):
            self.statements.append((statement, params))

        def fetchone(self):
            return 15, datetime(2025, 1, 1, tzinfo=timezone.utc)

        def executemany(self, statement, rows):
            self.batches.append((statement, list(rows)))

    class Connection:
        def __init__(self):
            self.fake_cursor = SnapshotPersistenceTests.Cursor()
            self.commits = 0

        def cursor(self):
            return self.fake_cursor

        def commit(self):
            self.commits += 1

    def test_snapshot_insert_keeps_capture_time_and_payload_in_correct_columns(self):
        connection = self.Connection()
        auctions = {
            "auctions": [
                {
                    "id": 42,
                    "item": {"id": 100},
                    "quantity": 3,
                    "buyout": 900,
                }
            ]
        }

        counts = save_snapshot(connection, 1, 8, "Alliance", auctions, {})

        self.assertEqual(counts, (1, 0))
        inserted = connection.fake_cursor.batches[0][1][0]
        self.assertEqual(inserted[0:5], (15, "eu", 1, 8, "Alliance"))
        self.assertEqual(inserted[5:13], ("auction", "42", 100, 3, 900, None, 300, None))
        self.assertEqual(inserted[13], datetime(2025, 1, 1, tzinfo=timezone.utc))
        self.assertEqual(inserted[14].obj["id"], 42)
        self.assertIn(
            "DELETE FROM forever_current_listings",
            connection.fake_cursor.statements[1][0],
        )
        self.assertIn(
            "INSERT INTO forever_item_price_history",
            connection.fake_cursor.batches[1][0],
        )
        self.assertEqual(
            connection.fake_cursor.batches[1][1][0][7:],
            (300, 1, 3),
        )
        self.assertIn(
            "forever_item_categories",
            connection.fake_cursor.batches[2][0],
        )
        self.assertIn(
            "INSERT INTO forever_market_value_history",
            connection.fake_cursor.statements[2][0],
        )
        self.assertEqual(
            connection.fake_cursor.statements[2][1],
            (
                15,
                "eu",
                1,
                8,
                "Alliance",
                datetime(2025, 1, 1, tzinfo=timezone.utc),
                900,
                1,
            ),
        )
        self.assertIn(
            "SET price_history_recorded = TRUE",
            connection.fake_cursor.statements[3][0],
        )
        self.assertEqual(connection.commits, 1)


class MarketValueBackfillTests(unittest.TestCase):
    class Cursor:
        def __init__(self, has_summaries):
            self.has_summaries = has_summaries
            self.statements = []

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, statement, _params=None):
            self.statements.append(statement)

        def fetchone(self):
            return (self.has_summaries,)

    class Connection:
        def __init__(self, has_summaries):
            self.fake_cursor = MarketValueBackfillTests.Cursor(has_summaries)
            self.commits = 0

        def cursor(self):
            return self.fake_cursor

        def commit(self):
            self.commits += 1

    def test_backfills_market_summaries_once_from_item_history(self):
        connection = self.Connection(has_summaries=False)

        backfill_market_value_history(connection)

        self.assertEqual(len(connection.fake_cursor.statements), 2)
        insert = connection.fake_cursor.statements[1]
        self.assertIn("INSERT INTO forever_market_value_history", insert)
        self.assertIn("LEFT JOIN forever_item_price_history", insert)
        self.assertIn("history.quantity_available", insert)
        self.assertEqual(connection.commits, 1)

    def test_skips_backfill_when_market_summaries_exist(self):
        connection = self.Connection(has_summaries=True)

        backfill_market_value_history(connection)

        self.assertEqual(len(connection.fake_cursor.statements), 1)
        self.assertEqual(connection.commits, 0)


class ItemCategoryPersistenceTests(unittest.TestCase):
    class Cursor:
        def __init__(self):
            self.statements = []

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, statement, params=None):
            self.statements.append((statement, params))

    class Connection:
        def __init__(self):
            self.fake_cursor = ItemCategoryPersistenceTests.Cursor()
            self.commits = 0

        def cursor(self):
            return self.fake_cursor

        def commit(self):
            self.commits += 1

    def test_saves_blizzard_item_name_for_treemap_labels(self):
        connection = self.Connection()

        save_item_category(
            connection,
            100,
            {"item_name": "Bolt of Cloth", "category_name": "Cloth"},
        )

        statements = connection.fake_cursor.statements
        self.assertIn("INSERT INTO forever_items", statements[0][0])
        self.assertEqual(statements[0][1], (100, "Bolt of Cloth"))
        self.assertIn("UPDATE forever_item_categories", statements[1][0])
        self.assertEqual(connection.commits, 1)


class PendingItemCategoryLookupTests(unittest.TestCase):
    class Cursor:
        def __init__(self):
            self.statement = None
            self.params = None

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, statement, params):
            self.statement = statement
            self.params = params

        def fetchall(self):
            return [(100,)]

    class Connection:
        def __init__(self):
            self.fake_cursor = PendingItemCategoryLookupTests.Cursor()

        def cursor(self):
            return self.fake_cursor

    def test_includes_completed_items_without_cached_names(self):
        connection = self.Connection()

        item_ids = pending_item_category_ids(connection, 1000)

        self.assertEqual(item_ids, [100])
        self.assertIn("LEFT JOIN forever_items", connection.fake_cursor.statement)
        self.assertIn(
            "categories.lookup_state = 'complete'",
            connection.fake_cursor.statement,
        )
        self.assertIn("items.name IS NULL", connection.fake_cursor.statement)
        self.assertEqual(connection.fake_cursor.params, (1000,))


class PriceHistoryBackfillTests(unittest.TestCase):
    def test_backfills_history_from_saved_raw_snapshots(self):
        captured_at = datetime(2025, 1, 1, tzinfo=timezone.utc)
        snapshot = (
            15,
            "eu",
            1,
            8,
            "Alliance",
            captured_at,
            {
                "auctions": {
                    "auctions": [
                        {
                            "id": 42,
                            "item": {"id": 100},
                            "quantity": 2,
                            "buyout": 600,
                        }
                    ]
                },
                "commodities": {"auctions": []},
            },
        )

        class Connection:
            def __init__(self):
                self.pending_snapshots = [snapshot]
                self.history_rows = []
                self.commits = 0

            def cursor(self):
                return Cursor(self)

            def commit(self):
                self.commits += 1

        class Cursor:
            def __init__(self, connection):
                self.connection = connection
                self.results = []

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def execute(self, statement, _params=None):
                if "FROM forever_auction_snapshots" in statement:
                    self.results = self.connection.pending_snapshots
                    self.connection.pending_snapshots = []

            def fetchall(self):
                return self.results

            def executemany(self, _statement, rows):
                self.connection.history_rows.extend(rows)

        connection = Connection()

        backfill_price_history(connection)

        self.assertEqual(
            connection.history_rows,
            [
                (15, "eu", 1, 8, "Alliance", 100, captured_at, 300, 1, 2)
            ],
        )
        self.assertEqual(connection.commits, 2)


class ItemCategoryUpdateTests(unittest.TestCase):
    @patch("app.collector.save_item_category")
    @patch(
        "app.collector.item_category",
        return_value={"category_name": "Cloth"},
    )
    @patch("app.collector.pending_item_category_ids", return_value=[100])
    def test_caches_categories_for_pending_current_items(
        self, pending, fetch_category, save_category
    ):
        session = object()
        connection = object()

        collector.update_item_categories(session, connection, "token")

        pending.assert_called_once_with(
            connection, collector.MAX_CATEGORY_LOOKUPS_PER_POLL
        )
        fetch_category.assert_called_once_with(session, 100, "token")
        save_category.assert_called_once_with(
            connection, 100, {"category_name": "Cloth"}
        )


class CollectOnceTests(unittest.TestCase):
    @patch("app.collector.update_item_categories")
    @patch("app.collector.save_snapshot", return_value=(1, 2))
    @patch("app.collector.fetch_json")
    @patch("app.collector.get_access_token", return_value="token")
    def test_saves_ruleset_house_and_commodity_snapshot(
        self, get_token, fetch, save, update_categories
    ):
        ruleset_index = {"rulesets": [{"id": 1}, {"id": 2}]}
        house_index = {
            "auctions": [
                {"id": 110, "name": {"en_GB": "Alliance Auction House"}},
                {"id": 111, "name": {"en_GB": "Alliance Auction House"}},
            ]
        }
        auctions = {"auctions": [{"id": 10}]}
        commodities = {"auctions": [{"id": 11}, {"id": 12}]}
        fetch.side_effect = [
            ruleset_index,
            house_index,
            auctions,
            commodities,
        ]
        connection = object()

        session = object()
        result = collector.collect_once(session, connection, object())

        self.assertEqual(result, (1, 0, 1))
        self.assertEqual(
            save.call_args_list,
            [
                call(
                    connection,
                    1,
                    110,
                    "Alliance Auction House",
                    auctions,
                    commodities,
                )
            ],
        )
        self.assertEqual(fetch.call_count, 4)
        update_categories.assert_called_once_with(session, connection, "token")

    @patch("app.collector.update_item_categories")
    @patch("app.collector.save_snapshot", return_value=(1, 1))
    @patch("app.collector.fetch_json")
    @patch("app.collector.get_access_token", return_value="token")
    def test_uses_inline_commodities_when_endpoint_is_unavailable(
        self, get_token, fetch, save, _update_categories
    ):
        auctions = {"auctions": [{"id": 10}], "commodities": [{"id": 11}]}
        fetch.side_effect = [
            {"rulesets": [{"id": 1}]},
            {
                "auctions": [
                    {"id": 110, "name": "Alliance Auction House"},
                    {"id": 111, "name": "Alliance Auction House"},
                ]
            },
            auctions,
            collector.requests.HTTPError("not available"),
        ]

        result = collector.collect_once(object(), object(), object())

        self.assertEqual(result, (1, 0, 1))
        self.assertEqual(
            save.call_args.args[-1],
            {"auctions": [{"id": 11}]},
        )


if __name__ == "__main__":
    unittest.main()
