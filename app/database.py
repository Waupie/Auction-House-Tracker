import logging

from psycopg.types.json import Jsonb

from app.config import REGION


logger = logging.getLogger("auction_collector")


def auction_count(payload):
    auctions = payload.get("auctions", [])
    if not isinstance(auctions, list):
        raise ValueError("Auction response has an invalid auctions list.")
    return len(auctions)


def commodity_count(payload):
    auctions = payload.get("auctions", [])
    if not isinstance(auctions, list):
        raise ValueError("Commodity response has an invalid auctions list.")
    return len(auctions)


def initialize_database(connection):
    with connection.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS forever_auction_snapshots (
                id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                region TEXT NOT NULL,
                ruleset_id INTEGER NOT NULL,
                auction_house_id INTEGER NOT NULL,
                auction_house_name TEXT NOT NULL,
                captured_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                auction_count INTEGER NOT NULL,
                commodity_count INTEGER NOT NULL,
                payload JSONB NOT NULL,
                price_history_recorded BOOLEAN NOT NULL DEFAULT FALSE
            )
            """
        )
        cursor.execute(
            """
            ALTER TABLE forever_auction_snapshots
            ADD COLUMN IF NOT EXISTS price_history_recorded
                BOOLEAN NOT NULL DEFAULT FALSE
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS forever_items (
                item_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS forever_item_categories (
                item_id INTEGER PRIMARY KEY,
                item_class_id INTEGER,
                item_class_name TEXT,
                item_subclass_id INTEGER,
                item_subclass_name TEXT,
                category_name TEXT,
                lookup_state TEXT NOT NULL DEFAULT 'pending'
                    CHECK (lookup_state IN ('pending', 'complete', 'unavailable')),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS forever_current_listings (
                snapshot_id BIGINT NOT NULL
                    REFERENCES forever_auction_snapshots (id) ON DELETE CASCADE,
                region TEXT NOT NULL,
                ruleset_id INTEGER NOT NULL,
                auction_house_id INTEGER NOT NULL,
                auction_house_name TEXT NOT NULL,
                listing_type TEXT NOT NULL
                    CHECK (listing_type IN ('auction', 'commodity')),
                auction_id TEXT NOT NULL,
                item_id INTEGER NOT NULL,
                quantity BIGINT NOT NULL CHECK (quantity > 0),
                buyout_copper BIGINT,
                bid_copper BIGINT,
                unit_price_copper BIGINT,
                time_left TEXT,
                captured_at TIMESTAMPTZ NOT NULL,
                payload JSONB NOT NULL,
                PRIMARY KEY
                    (region, ruleset_id, auction_house_id, listing_type, auction_id)
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS forever_item_price_history (
                snapshot_id BIGINT NOT NULL
                    REFERENCES forever_auction_snapshots (id) ON DELETE CASCADE,
                region TEXT NOT NULL,
                ruleset_id INTEGER NOT NULL,
                auction_house_id INTEGER NOT NULL,
                auction_house_name TEXT NOT NULL,
                item_id INTEGER NOT NULL,
                captured_at TIMESTAMPTZ NOT NULL,
                min_unit_price_copper BIGINT NOT NULL
                    CHECK (min_unit_price_copper > 0),
                listing_count BIGINT NOT NULL CHECK (listing_count > 0),
                quantity_available BIGINT NOT NULL
                    CHECK (quantity_available > 0),
                PRIMARY KEY (snapshot_id, item_id)
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS forever_market_value_history (
                snapshot_id BIGINT PRIMARY KEY
                    REFERENCES forever_auction_snapshots (id) ON DELETE CASCADE,
                region TEXT NOT NULL,
                ruleset_id INTEGER NOT NULL,
                auction_house_id INTEGER NOT NULL,
                auction_house_name TEXT NOT NULL,
                captured_at TIMESTAMPTZ NOT NULL,
                estimated_value_copper NUMERIC NOT NULL
                    CHECK (estimated_value_copper >= 0),
                item_count BIGINT NOT NULL CHECK (item_count >= 0)
            )
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS forever_snapshots_house_time_idx
            ON forever_auction_snapshots
                (region, ruleset_id, auction_house_id, captured_at DESC)
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS forever_current_item_price_idx
            ON forever_current_listings (item_id, unit_price_copper)
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS forever_item_history_lookup_idx
            ON forever_item_price_history
                (item_id, ruleset_id, auction_house_id, captured_at DESC)
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS forever_market_value_history_lookup_idx
            ON forever_market_value_history
                (region, ruleset_id, auction_house_id, captured_at DESC)
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS forever_item_category_pending_idx
            ON forever_item_categories (lookup_state, item_id)
            """
        )
        cursor.execute(
            """
            INSERT INTO forever_item_categories (item_id)
            SELECT DISTINCT item_id
            FROM forever_current_listings
            WHERE TRUE
            ON CONFLICT (item_id) DO NOTHING
            """
        )
    connection.commit()
    backfill_price_history(connection)
    backfill_market_value_history(connection)


def pending_item_category_ids(connection, limit):
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT DISTINCT categories.item_id
            FROM forever_item_categories AS categories
            JOIN forever_current_listings AS listings
              ON listings.item_id = categories.item_id
            LEFT JOIN forever_items AS items
              ON items.item_id = categories.item_id
            WHERE categories.lookup_state = 'pending'
               OR (
                   categories.lookup_state = 'complete'
                   AND items.name IS NULL
               )
            ORDER BY categories.item_id
            LIMIT %s
            """,
            (limit,),
        )
        return [row[0] for row in cursor.fetchall()]


def save_item_category(connection, item_id, category, lookup_state="complete"):
    if lookup_state not in ("complete", "unavailable"):
        raise ValueError("Unsupported item category lookup state.")
    with connection.cursor() as cursor:
        item_name = category.get("item_name")
        if item_name:
            cursor.execute(
                """
                INSERT INTO forever_items (item_id, name)
                VALUES (%s, %s)
                ON CONFLICT (item_id) DO UPDATE
                SET name = EXCLUDED.name, updated_at = NOW()
                """,
                (item_id, item_name),
            )
        cursor.execute(
            """
            UPDATE forever_item_categories
            SET item_class_id = %s,
                item_class_name = %s,
                item_subclass_id = %s,
                item_subclass_name = %s,
                category_name = %s,
                lookup_state = %s,
                updated_at = NOW()
            WHERE item_id = %s
            """,
            (
                category.get("item_class_id"),
                category.get("item_class_name"),
                category.get("item_subclass_id"),
                category.get("item_subclass_name"),
                category.get("category_name", "Uncategorized"),
                lookup_state,
                item_id,
            ),
        )
    connection.commit()


def _integer(value, description, required=False):
    if value is None and not required:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("Auction listing has an invalid {}.".format(description))
    return value


def normalized_listing_rows(auctions_payload, commodities_payload):
    rows = []
    auction_list = auctions_payload.get("auctions", [])
    commodity_list = commodities_payload.get("auctions", [])
    if not isinstance(auction_list, list) or not isinstance(commodity_list, list):
        raise ValueError("Auction snapshot contains an invalid listings list.")

    for listing_type, listings in (
        ("auction", auction_list),
        ("commodity", commodity_list),
    ):
        for listing in listings:
            if not isinstance(listing, dict):
                raise ValueError("Auction snapshot contains an invalid listing.")
            item = listing.get("item")
            auction_id = listing.get("id")
            item_id = item.get("id") if isinstance(item, dict) else None
            quantity = _integer(listing.get("quantity"), "quantity", required=True)
            if quantity < 1:
                raise ValueError("Auction listing quantity must be greater than zero.")
            if (
                isinstance(auction_id, bool)
                or not isinstance(auction_id, (int, str))
                or not str(auction_id)
            ):
                raise ValueError("Auction listing has an invalid ID.")
            item_id = _integer(item_id, "item ID", required=True)
            buyout = _integer(listing.get("buyout"), "buyout")
            bid = _integer(listing.get("bid"), "bid")
            unit_price = _integer(listing.get("unit_price"), "unit price")

            if listing_type == "commodity":
                if unit_price is None and buyout is not None:
                    unit_price = buyout // quantity
                if buyout is None and unit_price is not None:
                    buyout = unit_price * quantity
            elif buyout is not None and quantity:
                unit_price = buyout // quantity

            time_left = listing.get("time_left")
            if time_left is not None and not isinstance(time_left, str):
                raise ValueError("Auction listing has an invalid time_left value.")
            rows.append(
                (
                    listing_type,
                    str(auction_id),
                    item_id,
                    quantity,
                    buyout,
                    bid,
                    unit_price,
                    time_left,
                    Jsonb(listing),
                )
            )
    return rows


def _item_price_history_rows(
    snapshot_id,
    region,
    ruleset_id,
    auction_house_id,
    auction_house_name,
    captured_at,
    listings,
):
    summaries = {}
    for listing in listings:
        item_id, quantity, unit_price = listing[2], listing[3], listing[6]
        if unit_price is None or unit_price <= 0:
            continue
        summary = summaries.setdefault(item_id, [unit_price, 0, 0])
        summary[0] = min(summary[0], unit_price)
        summary[1] += 1
        summary[2] += quantity
    return [
        (
            snapshot_id,
            region,
            ruleset_id,
            auction_house_id,
            auction_house_name,
            item_id,
            captured_at,
            minimum_price,
            listing_count,
            quantity_available,
        )
        for item_id, (
            minimum_price,
            listing_count,
            quantity_available,
        ) in summaries.items()
    ]


def backfill_price_history(connection):
    processed = 0
    while True:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, region, ruleset_id, auction_house_id,
                       auction_house_name, captured_at, payload
                FROM forever_auction_snapshots
                WHERE NOT price_history_recorded
                ORDER BY id
                LIMIT 10
                """
            )
            snapshots = cursor.fetchall()
            if not snapshots:
                break

            for (
                snapshot_id,
                region,
                ruleset_id,
                auction_house_id,
                auction_house_name,
                captured_at,
                payload,
            ) in snapshots:
                try:
                    if not isinstance(payload, dict):
                        raise ValueError("Snapshot payload is not an object.")
                    auctions_payload = payload.get("auctions")
                    commodities_payload = payload.get("commodities")
                    if not isinstance(auctions_payload, dict) or not isinstance(
                        commodities_payload, dict
                    ):
                        raise ValueError("Snapshot payload has no auction data.")
                    listings = normalized_listing_rows(
                        auctions_payload, commodities_payload
                    )
                except ValueError:
                    logger.exception(
                        "Could not backfill price history for snapshot %s; "
                        "its raw payload is retained.",
                        snapshot_id,
                    )
                    listings = []

                history_rows = _item_price_history_rows(
                    snapshot_id,
                    region,
                    ruleset_id,
                    auction_house_id,
                    auction_house_name,
                    captured_at,
                    listings,
                )
                if history_rows:
                    cursor.executemany(
                        """
                        INSERT INTO forever_item_price_history
                            (snapshot_id, region, ruleset_id, auction_house_id,
                             auction_house_name, item_id, captured_at,
                             min_unit_price_copper, listing_count,
                             quantity_available)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (snapshot_id, item_id) DO NOTHING
                        """,
                        history_rows,
                    )
                cursor.execute(
                    """
                    UPDATE forever_auction_snapshots
                    SET price_history_recorded = TRUE
                    WHERE id = %s
                    """,
                    (snapshot_id,),
                )
            connection.commit()
            processed += len(snapshots)

    connection.commit()
    if processed:
        logger.info("Backfilled price history for %s saved snapshots.", processed)


def backfill_market_value_history(connection):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT EXISTS (SELECT 1 FROM forever_market_value_history)"
        )
        if cursor.fetchone()[0]:
            return

        cursor.execute(
            """
            INSERT INTO forever_market_value_history
                (snapshot_id, region, ruleset_id, auction_house_id,
                 auction_house_name, captured_at, estimated_value_copper,
                 item_count)
            SELECT snapshots.id,
                   snapshots.region,
                   snapshots.ruleset_id,
                   snapshots.auction_house_id,
                   snapshots.auction_house_name,
                   snapshots.captured_at,
                   COALESCE(
                       SUM(
                           history.min_unit_price_copper::NUMERIC
                           * history.quantity_available
                       ),
                       0
                   ),
                   COUNT(history.item_id)::BIGINT
            FROM forever_auction_snapshots AS snapshots
            LEFT JOIN forever_item_price_history AS history
              ON history.snapshot_id = snapshots.id
            GROUP BY snapshots.id, snapshots.region, snapshots.ruleset_id,
                     snapshots.auction_house_id, snapshots.auction_house_name,
                     snapshots.captured_at
            """
        )
    connection.commit()


def save_snapshot(
    connection,
    ruleset_id,
    auction_house_id,
    auction_house_name,
    auctions_payload,
    commodities_payload,
):
    total_auctions = auction_count(auctions_payload)
    total_commodities = commodity_count(commodities_payload)
    listings = normalized_listing_rows(auctions_payload, commodities_payload)
    snapshot = {
        "auctions": auctions_payload,
        "commodities": commodities_payload,
    }
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO forever_auction_snapshots
                (region, ruleset_id, auction_house_id, auction_house_name,
                 auction_count, commodity_count, payload)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id, captured_at
            """,
            (
                REGION,
                ruleset_id,
                auction_house_id,
                auction_house_name,
                total_auctions,
                total_commodities,
                Jsonb(snapshot),
            ),
        )
        snapshot_id, captured_at = cursor.fetchone()
        cursor.execute(
            """
            DELETE FROM forever_current_listings
            WHERE region = %s AND ruleset_id = %s AND auction_house_id = %s
            """,
            (REGION, ruleset_id, auction_house_id),
        )
        if listings:
            cursor.executemany(
                """
                INSERT INTO forever_current_listings
                    (snapshot_id, region, ruleset_id, auction_house_id,
                     auction_house_name, listing_type, auction_id, item_id,
                     quantity, buyout_copper, bid_copper, unit_price_copper,
                     time_left, captured_at, payload)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [
                    (
                        snapshot_id,
                        REGION,
                        ruleset_id,
                        auction_house_id,
                        auction_house_name,
                        *listing[:-1],
                        captured_at,
                        listing[-1],
                    )
                    for listing in listings
                ],
            )
        history_rows = _item_price_history_rows(
            snapshot_id,
            REGION,
            ruleset_id,
            auction_house_id,
            auction_house_name,
            captured_at,
            listings,
        )
        if history_rows:
            cursor.executemany(
                """
                INSERT INTO forever_item_price_history
                    (snapshot_id, region, ruleset_id, auction_house_id,
                     auction_house_name, item_id, captured_at,
                     min_unit_price_copper, listing_count, quantity_available)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                history_rows,
            )
        cursor.execute(
            """
            INSERT INTO forever_market_value_history
                (snapshot_id, region, ruleset_id, auction_house_id,
                 auction_house_name, captured_at, estimated_value_copper,
                 item_count)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                snapshot_id,
                REGION,
                ruleset_id,
                auction_house_id,
                auction_house_name,
                captured_at,
                sum(row[7] * row[9] for row in history_rows),
                len(history_rows),
            ),
        )
        cursor.executemany(
            """
            INSERT INTO forever_item_categories (item_id)
            VALUES (%s)
            ON CONFLICT (item_id) DO NOTHING
            """,
            [
                (item_id,)
                for item_id in sorted({listing[2] for listing in listings})
            ],
        )
        cursor.execute(
            """
            UPDATE forever_auction_snapshots
            SET price_history_recorded = TRUE
            WHERE id = %s
            """,
            (snapshot_id,),
        )
    connection.commit()
    return total_auctions, total_commodities
