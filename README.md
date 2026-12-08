# WoW Auction House Tracker

A small app for collecting and searching the **EU WoW Forever** Auction House.
It uses Blizzard's Game Data API and saves the auction and commodity JSON
responses for each ruleset and auction house to PostgreSQL after every polling
cycle. A web page looks up item names and displays the cheapest current
Alliance Auction House listing (house 110) on PvP ruleset 1 (not Roleplay PvP),
plus its price history.

Blizzard provides periodic auction snapshots, not a real-time stream. The
default is one poll per hour; the delay is configurable. Each poll discovers
the current EU rulesets and auction houses, then fetches each house sequentially.

## Run with Docker Compose

1. Register an API client in the [Blizzard Developer Portal](https://develop.battle.net/access/clients).
2. Copy `.env.example` to `.env` and set the client ID, client secret, and a
   strong PostgreSQL password.
3. Start the database, collector, and search page:

   ```sh
   docker compose up --build -d
   ```

4. Open [http://localhost:8000](http://localhost:8000) to search by item name.
   The page shows buyout prices from the latest collected snapshot; it does not
   show completed sale prices or live updates.

5. Follow collection progress:

   ```sh
   docker compose logs -f collector
   ```

PostgreSQL data is kept in the `postgres_data` Docker volume across restarts.
The database is not published to the host by default.

## Configuration

| Variable | Default | Description |
| --- | --- | --- |
| `BLIZZARD_CLIENT_ID` | — | Blizzard API client ID |
| `BLIZZARD_CLIENT_SECRET` | — | Blizzard API client secret |
| `POSTGRES_PASSWORD` | — | Password for the PostgreSQL service |
| `POLL_INTERVAL_SECONDS` | `3600` | Delay after each poll completes |
| `LOG_LEVEL` | `INFO` | Python logging level |

## Code layout

- `app/config.py` defines application settings and shared collection constants.
- `app/blizzard.py` handles Blizzard API authentication, requests, and response parsing.
- `app/database.py` owns the database schema, listing normalization, and snapshot persistence.
- `app/collector.py` coordinates polling and remains the collector's executable entry point.
- `app/web.py` serves the FastAPI page and search endpoint.

## Stored data

Each row in `forever_auction_snapshots` contains the region (`eu`), ruleset ID,
auction house ID and name, capture timestamp, auction and commodity counts, and
the full API responses in `payload`. Keeping full snapshots is storage-intensive:
database size grows with the number of rulesets, listings, and polling cycles.

`forever_current_listings` contains normalized auction and commodity listings
for the latest successful snapshot of each ruleset and auction house. The
collector replaces these rows when it saves a new snapshot, while historical
JSON snapshots remain intact. `forever_items` caches item IDs and names
returned by Blizzard's item search API.
Item icons are fetched from Blizzard's item-media API during search; an
unavailable icon does not prevent price results from loading.

`forever_item_price_history` stores the lowest available unit price per item in
each saved house snapshot, along with listing count and available quantity.
Auction prices use buyouts; commodities use their unit prices. The search page
initially loads the most recent 7 days and loads other ranges on demand. Charts
offer rolling 24-hour, 7-day, 30-day, 90-day, 365-day, and all-time views.
Vertical guides mark calendar-day, week, month, or year boundaries according
to the selected range.
On startup, the collector backfills the history table from retained snapshots
that predate this feature. These are observed listing prices, not completed
sale prices.

The home page compares hourly snapshot prices across four UTC day periods.
It reports an item's cheapest and priciest median periods when at least five
days of history are available, each period has observations on at least three
days, the cheaper-period median exceeds 50 silver, and the median price gap
is at least 10%. Click a pattern to search for that item. These patterns
describe posted listing prices and are not guarantees of completed sales or
profit.

The market value graph estimates the total value of available inventory at
each snapshot by multiplying each item's lowest unit price by its available
quantity. The summary is saved with each snapshot and backfilled once from
existing item history; graph requests read these per-snapshot totals rather
than aggregating every item row. It offers the same rolling time ranges as
item price history.

The category heatmap is a treemap of the latest saved Alliance snapshot,
grouped by Blizzard item subclass (for example, Cloth or Cooking). Rectangle
area represents available quantity; color and labels can show lowest unit
price, quantity, or listing count. Select a category to zoom in on its items.
Every view excludes items whose lowest current unit price is 50 silver or less.
Category metadata is fetched and cached by the collector, up to 1,000 items per
polling cycle; items with pending or unavailable metadata are grouped as
Uncategorized. Uncategorized items are hidden by default and can be included
with the heatmap's "Show uncategorized" checkbox.

## Run tests

```sh
python -m unittest discover -s tests
```
