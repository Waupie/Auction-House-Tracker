import logging
import os
import time

import psycopg
import requests

from app.blizzard import (
    _localized_name,
    auction_house_path,
    auction_houses,
    create_http_session,
    fetch_json,
    get_access_token,
    item_category,
    rulesets,
)
from app.config import (
    PVP_ALLIANCE_AUCTION_HOUSE_ID,
    PVP_RULESET_ID,
    Settings,
)
from app.database import (
    auction_count,
    initialize_database,
    pending_item_category_ids,
    save_item_category,
    save_snapshot,
)


logger = logging.getLogger("auction_collector")
MAX_CATEGORY_LOOKUPS_PER_POLL = 1000


def _house_name(entry):
    return _localized_name(entry.get("name")) or "Auction house"


def update_item_categories(session, connection, token):
    item_ids = pending_item_category_ids(
        connection, MAX_CATEGORY_LOOKUPS_PER_POLL
    )
    updated = 0
    for item_id in item_ids:
        try:
            category = item_category(session, item_id, token)
        except requests.HTTPError as error:
            if error.response is None or error.response.status_code != 404:
                logger.warning(
                    "Could not retrieve category for item %s; it will be "
                    "retried during the next poll.",
                    item_id,
                    exc_info=True,
                )
                break
            logger.warning(
                "Blizzard has no item data for item %s; it will be grouped "
                "as Uncategorized.",
                item_id,
            )
            category = {"category_name": "Uncategorized"}
            save_item_category(
                connection, item_id, category, lookup_state="unavailable"
            )
            updated += 1
            continue
        except requests.RequestException:
            logger.warning(
                "Could not retrieve category for item %s; it will be "
                "retried during the next poll.",
                item_id,
                exc_info=True,
            )
            break
        except ValueError:
            logger.exception(
                "Blizzard returned invalid category data for item %s; it "
                "will be grouped as Uncategorized.",
                item_id,
            )
            category = {"category_name": "Uncategorized"}
            save_item_category(
                connection, item_id, category, lookup_state="unavailable"
            )
        else:
            save_item_category(connection, item_id, category)
        updated += 1

    if updated:
        logger.info("Cached categories for %s items.", updated)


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

    update_item_categories(session, connection, token)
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
