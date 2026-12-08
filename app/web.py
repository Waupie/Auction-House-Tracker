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
    item_icon_url,
    search_items,
)
from app.config import (
    PVP_ALLIANCE_AUCTION_HOUSE_ID,
    PVP_RULESET_ID,
    REGION,
    Settings,
)


logger = logging.getLogger("auction_search")
HISTORY_RANGE_DAYS = {
    "24h": 1,
    "7d": 7,
    "1m": 30,
    "3m": 90,
    "1y": 365,
    "all": None,
}
CATEGORY_HEATMAP_METRICS = {
    "price": "Lowest unit price",
    "quantity": "Total quantity",
    "listings": "Number of listings",
}
HEATMAP_MIN_UNIT_PRICE_COPPER = 5_000
INSIGHT_MIN_HISTORY_DAYS = 5
INSIGHT_MIN_PERIOD_DAYS = 3
INSIGHT_MIN_PRICE_GAP_PERCENT = 10
INSIGHT_MIN_ITEM_PRICE_COPPER = HEATMAP_MIN_UNIT_PRICE_COPPER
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


def _read_price_history(cursor, item_ids, history_range):
    history_by_item = {item_id: [] for item_id in item_ids}
    days = HISTORY_RANGE_DAYS[history_range]
    range_filter = (
        "AND captured_at >= NOW() - (%s * INTERVAL '1 day')"
        if days is not None
        else ""
    )
    params = [
        item_ids,
        PVP_RULESET_ID,
        PVP_ALLIANCE_AUCTION_HOUSE_ID,
        "Alliance%",
    ]
    if days is not None:
        params.append(days)

    cursor.execute(
        """
        SELECT item_id, ruleset_id, auction_house_id,
               auction_house_name, captured_at,
               min_unit_price_copper, listing_count,
               quantity_available
        FROM forever_item_price_history
        WHERE item_id = ANY(%s)
          AND ruleset_id = %s
          AND auction_house_id = %s
          AND auction_house_name ILIKE %s
          {range_filter}
        ORDER BY item_id, ruleset_id, auction_house_id, captured_at
        """.format(range_filter=range_filter),
        tuple(params),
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
    return history_by_item


@app.get("/", response_class=HTMLResponse)
def home():
    return HTML_PATH.read_text(encoding="utf-8")


@app.get("/api/insights")
def insights():
    settings = _settings()
    try:
        with _connect(settings) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    WITH history AS (
                        SELECT item_id, captured_at, min_unit_price_copper,
                               (captured_at AT TIME ZONE 'UTC')::date
                                   AS capture_date,
                               CASE
                                   WHEN EXTRACT(HOUR FROM
                                       captured_at AT TIME ZONE 'UTC') < 6
                                       THEN 'Overnight (00-05 UTC)'
                                   WHEN EXTRACT(HOUR FROM
                                       captured_at AT TIME ZONE 'UTC') < 12
                                       THEN 'Morning (06-11 UTC)'
                                   WHEN EXTRACT(HOUR FROM
                                       captured_at AT TIME ZONE 'UTC') < 18
                                       THEN 'Afternoon (12-17 UTC)'
                                   ELSE 'Evening (18-23 UTC)'
                               END AS period
                        FROM forever_item_price_history
                        WHERE region = %s
                          AND ruleset_id = %s
                          AND auction_house_id = %s
                          AND auction_house_name ILIKE %s
                    ),
                    eligible_items AS (
                        SELECT item_id,
                               COUNT(DISTINCT capture_date) AS history_days
                        FROM history
                        GROUP BY item_id
                        HAVING MAX(captured_at) - MIN(captured_at)
                                   >= (%s * INTERVAL '1 day')
                           AND COUNT(DISTINCT capture_date) >= %s
                    ),
                    period_stats AS (
                        SELECT history.item_id, history.period,
                               percentile_cont(0.5) WITHIN GROUP (
                                   ORDER BY history.min_unit_price_copper
                               ) AS median_price,
                               COUNT(*) AS observations,
                               COUNT(DISTINCT history.capture_date)
                                   AS active_days
                        FROM history
                        JOIN eligible_items USING (item_id)
                        GROUP BY history.item_id, history.period
                        HAVING COUNT(DISTINCT history.capture_date) >= %s
                    ),
                    ranked_periods AS (
                        SELECT *,
                               ROW_NUMBER() OVER (
                                   PARTITION BY item_id
                                   ORDER BY median_price, period
                               ) AS cheapest_rank,
                               ROW_NUMBER() OVER (
                                   PARTITION BY item_id
                                   ORDER BY median_price DESC, period DESC
                               ) AS priciest_rank
                        FROM period_stats
                    )
                    SELECT cheapest.item_id,
                           COALESCE(items.name,
                                    'Item #' || cheapest.item_id::TEXT),
                           cheapest.period, cheapest.median_price,
                           cheapest.observations, cheapest.active_days,
                           priciest.period, priciest.median_price,
                           priciest.observations, priciest.active_days,
                           100.0 * (priciest.median_price
                                    - cheapest.median_price)
                               / cheapest.median_price AS gap_percent
                    FROM ranked_periods AS cheapest
                    JOIN ranked_periods AS priciest
                      ON priciest.item_id = cheapest.item_id
                    LEFT JOIN forever_items AS items
                      ON items.item_id = cheapest.item_id
                    WHERE cheapest.cheapest_rank = 1
                      AND priciest.priciest_rank = 1
                      AND cheapest.period <> priciest.period
                      AND priciest.median_price > cheapest.median_price
                      AND cheapest.median_price > %s
                      AND 100.0 * (priciest.median_price
                                   - cheapest.median_price)
                              / cheapest.median_price >= %s
                    ORDER BY gap_percent DESC
                    LIMIT 50
                    """,
                    (
                        REGION,
                        PVP_RULESET_ID,
                        PVP_ALLIANCE_AUCTION_HOUSE_ID,
                        "Alliance%",
                        INSIGHT_MIN_HISTORY_DAYS,
                        INSIGHT_MIN_HISTORY_DAYS,
                        INSIGHT_MIN_PERIOD_DAYS,
                        INSIGHT_MIN_ITEM_PRICE_COPPER,
                        INSIGHT_MIN_PRICE_GAP_PERCENT,
                    ),
                )
                patterns = [
                    {
                        "item_id": row[0],
                        "item_name": row[1],
                        "cheaper_period": row[2],
                        "cheaper_median_price_copper": row[3],
                        "cheaper_observations": row[4],
                        "cheaper_active_days": row[5],
                        "pricier_period": row[6],
                        "pricier_median_price_copper": row[7],
                        "pricier_observations": row[8],
                        "pricier_active_days": row[9],
                        "gap_percent": row[10],
                    }
                    for row in cursor.fetchall()
                ]
    except psycopg.Error as error:
        logger.exception("Could not analyze auction price history.")
        raise HTTPException(
            status_code=503,
            detail="Auction database is unavailable. Check the web service logs.",
        ) from error

    return {
        "patterns": patterns,
        "minimum_history_days": INSIGHT_MIN_HISTORY_DAYS,
        "minimum_period_days": INSIGHT_MIN_PERIOD_DAYS,
        "minimum_price_gap_percent": INSIGHT_MIN_PRICE_GAP_PERCENT,
        "minimum_item_price_copper": INSIGHT_MIN_ITEM_PRICE_COPPER,
    }


@app.get("/api/category-heatmap")
def category_heatmap(
    metric: str = Query("price"),
    show_uncategorized: bool = Query(False),
):
    if metric not in CATEGORY_HEATMAP_METRICS:
        raise HTTPException(
            status_code=422,
            detail="Unsupported category heatmap metric.",
        )

    settings = _settings()
    try:
        with _connect(settings) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT COALESCE(
                               categories.category_name,
                               categories.item_subclass_name,
                               categories.item_class_name,
                               'Uncategorized'
                           ),
                           listings.item_id,
                           COALESCE(items.name,
                                    'Item #' || listings.item_id::TEXT),
                           MIN(listings.unit_price_copper)
                               FILTER (WHERE listings.unit_price_copper > 0),
                           SUM(listings.quantity)::BIGINT,
                           COUNT(*)::BIGINT,
                           COUNT(DISTINCT listings.item_id)
                               FILTER (
                                   WHERE COALESCE(categories.lookup_state, 'pending')
                                         = 'pending'
                               ),
                           MAX(listings.captured_at)
                    FROM forever_current_listings AS listings
                    LEFT JOIN forever_item_categories AS categories
                      ON categories.item_id = listings.item_id
                    LEFT JOIN forever_items AS items
                      ON items.item_id = listings.item_id
                    WHERE listings.region = %s
                      AND listings.ruleset_id = %s
                      AND listings.auction_house_id = %s
                      AND listings.auction_house_name ILIKE %s
                      AND (
                          %s
                          OR COALESCE(
                                 categories.category_name,
                                 categories.item_subclass_name,
                                 categories.item_class_name,
                                 'Uncategorized'
                             ) <> 'Uncategorized'
                      )
                    GROUP BY COALESCE(
                                 categories.category_name,
                                 categories.item_subclass_name,
                                 categories.item_class_name,
                                 'Uncategorized'
                             ),
                             listings.item_id, items.name
                    HAVING MIN(listings.unit_price_copper)
                               FILTER (WHERE listings.unit_price_copper > 0)
                               > %s
                    ORDER BY 1, 3
                    """,
                    (
                        REGION,
                        PVP_RULESET_ID,
                        PVP_ALLIANCE_AUCTION_HOUSE_ID,
                        "Alliance%",
                        show_uncategorized,
                        HEATMAP_MIN_UNIT_PRICE_COPPER,
                    ),
                )
                categories_by_name = {}
                latest_capture = None
                for row in cursor.fetchall():
                    (
                        category_name,
                        item_id,
                        item_name,
                        lowest_price,
                        quantity,
                        listing_count,
                        pending_item_count,
                        captured_at,
                    ) = row
                    category = categories_by_name.setdefault(
                        category_name,
                        {
                            "name": category_name,
                            "lowest_unit_price_copper": None,
                            "quantity": 0,
                            "listing_count": 0,
                            "pending_item_count": 0,
                            "items": [],
                        },
                    )
                    item_price = (
                        int(lowest_price) if lowest_price is not None else None
                    )
                    category["items"].append(
                        {
                            "item_id": item_id,
                            "name": item_name,
                            "lowest_unit_price_copper": item_price,
                            "quantity": int(quantity),
                            "listing_count": int(listing_count),
                        }
                    )
                    category["quantity"] += int(quantity)
                    category["listing_count"] += int(listing_count)
                    category["pending_item_count"] += int(pending_item_count)
                    if item_price is not None and (
                        category["lowest_unit_price_copper"] is None
                        or item_price < category["lowest_unit_price_copper"]
                    ):
                        category["lowest_unit_price_copper"] = item_price
                    if captured_at is not None and (
                        latest_capture is None or captured_at > latest_capture
                    ):
                        latest_capture = captured_at
                categories = sorted(
                    categories_by_name.values(), key=lambda category: category["name"]
                )
    except psycopg.Error as error:
        logger.exception("Could not query the category heatmap.")
        raise HTTPException(
            status_code=503,
            detail="Auction database is unavailable. Check the web service logs.",
        ) from error

    return {
        "metric": metric,
        "metric_label": CATEGORY_HEATMAP_METRICS[metric],
        "show_uncategorized": show_uncategorized,
        "minimum_unit_price_copper": HEATMAP_MIN_UNIT_PRICE_COPPER,
        "categories": categories,
        "pending_item_count": sum(
            category["pending_item_count"] for category in categories
        ),
        "captured_at": (
            latest_capture.isoformat() if latest_capture is not None else None
        ),
    }


@app.get("/api/market-history")
def market_history(history_range: str = Query("7d", alias="range")):
    if history_range not in HISTORY_RANGE_DAYS:
        raise HTTPException(
            status_code=422,
            detail="Unsupported history range.",
        )

    days = HISTORY_RANGE_DAYS[history_range]
    range_filter = (
        "AND captured_at >= NOW() - (%s * INTERVAL '1 day')"
        if days is not None
        else ""
    )
    params = [
        REGION,
        PVP_RULESET_ID,
        PVP_ALLIANCE_AUCTION_HOUSE_ID,
        "Alliance%",
    ]
    if days is not None:
        params.append(days)

    settings = _settings()
    try:
        with _connect(settings) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT captured_at,
                           estimated_value_copper,
                           item_count
                    FROM forever_market_value_history
                    WHERE region = %s
                      AND ruleset_id = %s
                      AND auction_house_id = %s
                      AND auction_house_name ILIKE %s
                      {range_filter}
                    GROUP BY snapshot_id, captured_at
                    ORDER BY captured_at
                    """.format(range_filter=range_filter),
                    tuple(params),
                )
                history = [
                    {
                        "captured_at": captured_at.isoformat(),
                        "estimated_value_copper": int(estimated_value),
                        "item_count": int(item_count),
                    }
                    for captured_at, estimated_value, item_count
                    in cursor.fetchall()
                ]
    except psycopg.Error as error:
        logger.exception("Could not query the auction market history.")
        raise HTTPException(
            status_code=503,
            detail="Auction database is unavailable. Check the web service logs.",
        ) from error

    return {"range": history_range, "history": history}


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
            for item in items:
                try:
                    item["image_url"] = item_icon_url(
                        session, item["item_id"], token
                    )
                except (requests.RequestException, ValueError):
                    logger.warning(
                        "Could not retrieve an icon for item %s.",
                        item["item_id"],
                        exc_info=True,
                    )
                    item["image_url"] = None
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
                history_by_item = _read_price_history(cursor, item_ids, "7d")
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
                "image_url": item["image_url"],
                "listings": listings_by_item[item["item_id"]],
                "history": history_by_item[item["item_id"]],
            }
            for item in items
        ],
    }


@app.get("/api/history/{item_id}")
def history(item_id: int, history_range: str = Query("7d", alias="range")):
    if item_id < 1:
        raise HTTPException(status_code=422, detail="Item ID must be positive.")
    if history_range not in HISTORY_RANGE_DAYS:
        raise HTTPException(status_code=422, detail="Unsupported history range.")

    settings = _settings()
    try:
        with _connect(settings) as connection:
            with connection.cursor() as cursor:
                history_by_item = _read_price_history(
                    cursor, [item_id], history_range
                )
    except psycopg.Error as error:
        logger.exception("Could not query the auction database.")
        raise HTTPException(
            status_code=503,
            detail="Auction database is unavailable. Check the web service logs.",
        ) from error

    return {"item_id": item_id, "history": history_by_item[item_id]}
