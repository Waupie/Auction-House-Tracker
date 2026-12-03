import logging
from pathlib import Path

import psycopg
import requests
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.blizzard import (
    create_http_session,
    get_access_token,
    search_items,
)
from app.config import (
    PVP_ALLIANCE_AUCTION_HOUSE_ID,
    PVP_RULESET_ID,
    Settings,
)


logger = logging.getLogger("auction_search")
STATIC_PATH = Path(__file__).parent / "static"
HTML_PATH = STATIC_PATH / "index.html"
app = FastAPI(title="WoW Forever Auction Search")
app.mount("/static", StaticFiles(directory=STATIC_PATH), name="static")


def _settings():
    try:
        return Settings.from_env()
    except ValueError as error:
        logger.error("Application configuration is invalid: %s", error)
        raise HTTPException(
            status_code=503,
            detail="Auction search is not configured. Check the service environment.",
        ) from error


def _connect(settings):
    return psycopg.connect(
        host=settings.db_host,
        port=settings.db_port,
        dbname=settings.db_name,
        user=settings.db_user,
        password=settings.db_password,
    )


@app.get("/", response_class=HTMLResponse)
def home():
    return HTML_PATH.read_text(encoding="utf-8")


@app.get("/api/search")
def search(q: str = Query(min_length=2, max_length=80)):
    query = q.strip()
    if len(query) < 2:
        raise HTTPException(
            status_code=422,
            detail="Search text must contain at least two non-space characters.",
        )
    settings = _settings()
    try:
        with create_http_session() as session:
            token = get_access_token(session, settings)
            items = search_items(session, query, token)
    except (requests.RequestException, ValueError) as error:
        logger.exception("Could not search Blizzard's item catalog.")
        raise HTTPException(
            status_code=502,
            detail="Blizzard item search failed. Check the web service logs.",
        ) from error

    if not items:
        return {"query": query, "items": []}

    item_ids = [item["item_id"] for item in items]
    listings_by_item = {item_id: [] for item_id in item_ids}
    history_by_item = {item_id: [] for item_id in item_ids}
    try:
        with _connect(settings) as connection:
            with connection.cursor() as cursor:
                cursor.executemany(
                    """
                    INSERT INTO forever_items (item_id, name)
                    VALUES (%s, %s)
                    ON CONFLICT (item_id) DO UPDATE
                    SET name = EXCLUDED.name, updated_at = NOW()
                    """,
                    [(item["item_id"], item["name"]) for item in items],
                )
                cursor.execute(
                    """
                    SELECT DISTINCT ON (item_id)
                           item_id, ruleset_id, auction_house_id,
                           auction_house_name, listing_type, quantity,
                           buyout_copper, unit_price_copper, time_left,
                           captured_at
                    FROM forever_current_listings
                    WHERE item_id = ANY(%s)
                      AND ruleset_id = %s
                      AND auction_house_id = %s
                      AND auction_house_name ILIKE %s
                      AND unit_price_copper IS NOT NULL
                      AND unit_price_copper > 0
                    ORDER BY item_id, unit_price_copper, captured_at DESC
                    LIMIT 500
                    """,
                    (
                        item_ids,
                        PVP_RULESET_ID,
                        PVP_ALLIANCE_AUCTION_HOUSE_ID,
                        "Alliance%",
                    ),
                )
                for row in cursor.fetchall():
                    (
                        item_id,
                        ruleset_id,
                        auction_house_id,
                        auction_house_name,
                        listing_type,
                        quantity,
                        buyout_copper,
                        unit_price_copper,
                        time_left,
                        captured_at,
                    ) = row
                    listings_by_item[item_id].append(
                        {
                            "ruleset_id": ruleset_id,
                            "auction_house_id": auction_house_id,
                            "auction_house_name": auction_house_name,
                            "listing_type": listing_type,
                            "quantity": quantity,
                            "buyout_copper": buyout_copper,
                            "unit_price_copper": unit_price_copper,
                            "time_left": time_left,
                            "captured_at": captured_at.isoformat(),
                        }
                    )
                cursor.execute(
                    """
                    WITH history_series AS (
                        SELECT DISTINCT item_id, ruleset_id, auction_house_id
                        FROM forever_item_price_history
                        WHERE item_id = ANY(%s)
                          AND ruleset_id = %s
                          AND auction_house_id = %s
                          AND auction_house_name ILIKE %s
                    )
                    SELECT points.item_id, points.ruleset_id,
                           points.auction_house_id, points.auction_house_name,
                           points.captured_at, points.min_unit_price_copper,
                           points.listing_count, points.quantity_available
                    FROM history_series
                    CROSS JOIN LATERAL (
                        SELECT history.item_id, history.ruleset_id,
                               history.auction_house_id,
                               history.auction_house_name,
                               history.captured_at,
                               history.min_unit_price_copper,
                               history.listing_count,
                               history.quantity_available
                        FROM forever_item_price_history AS history
                        WHERE history.item_id = history_series.item_id
                          AND history.ruleset_id = history_series.ruleset_id
                          AND history.auction_house_id =
                              history_series.auction_house_id
                          AND history.auction_house_name ILIKE %s
                        ORDER BY history.captured_at DESC
                        LIMIT 720
                    ) AS points
                    ORDER BY points.item_id, points.ruleset_id,
                             points.auction_house_id, points.captured_at
                    """,
                    (
                        item_ids,
                        PVP_RULESET_ID,
                        PVP_ALLIANCE_AUCTION_HOUSE_ID,
                        "Alliance%",
                        "Alliance%",
                    ),
                )
                for row in cursor.fetchall():
                    (
                        item_id,
                        ruleset_id,
                        auction_house_id,
                        auction_house_name,
                        captured_at,
                        min_unit_price_copper,
                        listing_count,
                        quantity_available,
                    ) = row
                    history_by_item[item_id].append(
                        {
                            "ruleset_id": ruleset_id,
                            "auction_house_id": auction_house_id,
                            "auction_house_name": auction_house_name,
                            "captured_at": captured_at.isoformat(),
                            "min_unit_price_copper": min_unit_price_copper,
                            "listing_count": listing_count,
                            "quantity_available": quantity_available,
                        }
                    )
    except psycopg.Error as error:
        logger.exception("Could not query the auction database.")
        raise HTTPException(
            status_code=503,
            detail="Auction database is unavailable. Check the web service logs.",
        ) from error

    return {
        "query": query,
        "items": [
            {
                "item_id": item["item_id"],
                "name": item["name"],
                "listings": listings_by_item[item["item_id"]],
                "history": history_by_item[item["item_id"]],
            }
            for item in items
        ],
    }
