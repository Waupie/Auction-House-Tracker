import os
import sys

import psycopg


def main():
    with psycopg.connect(
        host=os.environ["DB_HOST"],
        port=os.environ.get("DB_PORT", "5432"),
        dbname=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        connect_timeout=3,
    ) as connection:
        ready = connection.execute(
            "SELECT to_regclass('public.forever_item_price_history') IS NOT NULL"
        ).fetchone()[0]
    sys.exit(0 if ready else 1)


if __name__ == "__main__":
    main()
