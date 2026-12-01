import logging
import os
import time
from dataclasses import dataclass

import psycopg
import requests
from psycopg.types.json import Jsonb
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


REGION = "eu"
API_BASE_URL = "https://{}.api.blizzard.com".format(REGION)
OAUTH_URL = "https://oauth.battle.net/token"
NAMESPACE = "dynamic-forever-{}".format(REGION)
LOCALE = "en_GB"
DEFAULT_POLL_INTERVAL_SECONDS = 3600
PVP_RULESET_ID = 1
PVP_ALLIANCE_AUCTION_HOUSE_ID = 110

logger = logging.getLogger("auction_collector")
_TOKEN_CACHE = {"client_id": None, "token": None, "expires_at": 0}


@dataclass(frozen=True)
class Settings:
    client_id: str
    client_secret: str
    db_host: str
    db_port: int
    db_name: str
    db_user: str
    db_password: str
    poll_interval_seconds: int

    @classmethod
    def from_env(cls):
        client_id = os.environ.get("BLIZZARD_CLIENT_ID")
        client_secret = os.environ.get("BLIZZARD_CLIENT_SECRET")
        if not client_id or not client_secret:
            raise ValueError(
                "Set BLIZZARD_CLIENT_ID and BLIZZARD_CLIENT_SECRET."
            )

        interval = int(
            os.environ.get(
                "POLL_INTERVAL_SECONDS", str(DEFAULT_POLL_INTERVAL_SECONDS)
            )
        )
        if interval < 1:
            raise ValueError("POLL_INTERVAL_SECONDS must be greater than zero.")

        return cls(
            client_id=client_id,
            client_secret=client_secret,
            db_host=os.environ.get("DB_HOST", "localhost"),
            db_port=int(os.environ.get("DB_PORT", "5432")),
            db_name=os.environ.get("DB_NAME", "auction_tracker"),
            db_user=os.environ.get("DB_USER", "auction_tracker"),
            db_password=os.environ.get("DB_PASSWORD", ""),
            poll_interval_seconds=interval,
        )


def create_http_session():
    retry = Retry(
        total=5,
        connect=5,
        read=5,
        backoff_factor=1,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(("GET", "POST")),
        respect_retry_after_header=True,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session = requests.Session()
    session.mount("https://", adapter)
    return session


def get_access_token(session, settings):
    if (
        _TOKEN_CACHE["client_id"] == settings.client_id
        and _TOKEN_CACHE["expires_at"] > time.time() + 60
    ):
        return _TOKEN_CACHE["token"]

    response = session.post(
        OAUTH_URL,
        auth=(settings.client_id, settings.client_secret),
        data={"grant_type": "client_credentials"},
        timeout=30,
    )
    response.raise_for_status()
    oauth_payload = response.json()
    if not isinstance(oauth_payload, dict):
        raise ValueError("The Blizzard OAuth response was not an object.")
    token = oauth_payload.get("access_token")
    if not isinstance(token, str) or not token:
        raise ValueError("The Blizzard OAuth response did not contain a token.")
    expires_in = oauth_payload.get("expires_in")
    if isinstance(expires_in, bool) or not isinstance(expires_in, int) or expires_in < 1:
        raise ValueError("The Blizzard OAuth response had an invalid expiry.")
    _TOKEN_CACHE.update(
        client_id=settings.client_id,
        token=token,
        expires_at=time.time() + expires_in,
    )
    return token


def fetch_json(session, path, token):
    response = session.get(
        API_BASE_URL + path,
        headers={"Authorization": "Bearer " + token},
        params={"namespace": NAMESPACE, "locale": LOCALE},
        timeout=60,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("Blizzard API returned a response that was not an object.")
    return payload


def _id_list(payload, key, description):
    entries = payload.get(key)
    if not isinstance(entries, list):
        raise ValueError("{} index has no {} list.".format(description, key))

    result = []
    for entry in entries:
        value = entry.get("id") if isinstance(entry, dict) else None
        if isinstance(value, bool) or not (
            isinstance(value, int) or isinstance(value, str) and value.isdigit()
        ):
            raise ValueError("{} index contains an invalid ID.".format(description))
        result.append((int(value), entry))

    if not result:
        raise ValueError("{} index contained no entries.".format(description))
    return result


def rulesets(index_payload):
    return _id_list(index_payload, "rulesets", "Ruleset")


def auction_houses(index_payload):
    return _id_list(index_payload, "auctions", "Auction-house")


def auction_house_path(ruleset_id, auction_house_id=None, commodities=False):
    path = "/data/wow/ruleset/{}/auctions/".format(ruleset_id)
    if auction_house_id is not None:
        path += str(auction_house_id)
    if commodities:
        path += "/commodities"
    return path


def _localized_name(value):
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return value.get(LOCALE) or next(iter(value.values()), "")
    return ""


def item_search_results(payload):
    results = payload.get("results")
    if not isinstance(results, list):
        raise ValueError("Blizzard item search response has no results list.")

    items = {}
    for result in results:
        data = result.get("data") if isinstance(result, dict) else None
        item_id = data.get("id") if isinstance(data, dict) else None
        name = _localized_name(data.get("name")) if isinstance(data, dict) else ""
        if isinstance(item_id, bool) or not isinstance(item_id, int) or not name:
            raise ValueError("Blizzard item search returned an invalid item.")
        items[item_id] = name
    return [{"item_id": item_id, "name": name} for item_id, name in items.items()]


def search_items(session, query, token):
    response = session.get(
        API_BASE_URL + "/data/wow/search/item",
        headers={"Authorization": "Bearer " + token},
        params={
            "namespace": "static-forever-{}".format(REGION),
            "name.{}".format(LOCALE): query,
            "_page": 1,
        },
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("Blizzard item search returned a non-object response.")
    return item_search_results(payload)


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
    connection.commit()
    backfill_price_history(connection)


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
            UPDATE forever_auction_snapshots
            SET price_history_recorded = TRUE
            WHERE id = %s
            """,
            (snapshot_id,),
        )
    connection.commit()
    return total_auctions, total_commodities


def _house_name(entry):
    return _localized_name(entry.get("name")) or "Auction house"


def collect_once(session, connection, settings):
    token = get_access_token(session, settings)
    ruleset_index = fetch_json(
        session, "/data/wow/ruleset/index", token
    )
    ruleset_entries = rulesets(ruleset_index)
    saved = 0
    failed = 0
    attempted = 0

    for ruleset_id, _ in ruleset_entries:
        if ruleset_id != PVP_RULESET_ID:
            continue
        try:
            house_index = fetch_json(
                session, auction_house_path(ruleset_id), token
            )
            houses = auction_houses(house_index)
        except (requests.RequestException, ValueError):
            attempted += 1
            failed += 1
            logger.exception(
                "Could not retrieve auction houses for EU ruleset %s.",
                ruleset_id,
            )
            continue

        if not any(
            house_id == PVP_ALLIANCE_AUCTION_HOUSE_ID
            for house_id, _ in houses
        ):
            attempted += 1
            failed += 1
            logger.error(
                "PvP ruleset %s did not include Alliance auction house %s.",
                ruleset_id,
                PVP_ALLIANCE_AUCTION_HOUSE_ID,
            )
            continue

        for house_id, house_entry in houses:
            if house_id != PVP_ALLIANCE_AUCTION_HOUSE_ID:
                continue
            attempted += 1
            name = _house_name(house_entry)
            try:
                auction_payload = fetch_json(
                    session,
                    auction_house_path(ruleset_id, house_id),
                    token,
                )
                auction_count(auction_payload)
                try:
                    commodities_payload = fetch_json(
                        session,
                        auction_house_path(
                            ruleset_id, house_id, commodities=True
                        ),
                        token,
                    )
                except requests.RequestException:
                    inline_commodities = auction_payload.get("commodities", [])
                    if not isinstance(inline_commodities, list):
                        raise ValueError(
                            "Auction response has an invalid commodities list."
                        )
                    commodities_payload = {"auctions": inline_commodities}

                counts = save_snapshot(
                    connection,
                    ruleset_id,
                    house_id,
                    name,
                    auction_payload,
                    commodities_payload,
                )
                saved += 1
                logger.info(
                    "Saved EU ruleset %s, house %s (%s): %s auctions, "
                    "%s commodities.",
                    ruleset_id,
                    house_id,
                    name,
                    counts[0],
                    counts[1],
                )
            except (requests.RequestException, ValueError):
                failed += 1
                logger.exception(
                    "Could not collect EU ruleset %s, house %s; it will be "
                    "retried during the next poll.",
                    ruleset_id,
                    house_id,
                )

    return saved, failed, attempted


def main():
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings = Settings.from_env()
    session = create_http_session()

    with psycopg.connect(
        host=settings.db_host,
        port=settings.db_port,
        dbname=settings.db_name,
        user=settings.db_user,
        password=settings.db_password,
    ) as connection:
        initialize_database(connection)
        logger.info(
            "Starting EU WoW Forever PvP Alliance auction collection; "
            "polling every %s seconds.",
            settings.poll_interval_seconds,
        )
        while True:
            try:
                saved, failed, attempted = collect_once(
                    session, connection, settings
                )
                logger.info(
                    "Poll complete: %s/%s auction houses saved, %s failed.",
                    saved,
                    attempted,
                    failed,
                )
            except (requests.RequestException, ValueError):
                logger.exception("Auction collection poll failed.")
            time.sleep(settings.poll_interval_seconds)


if __name__ == "__main__":
    main()
