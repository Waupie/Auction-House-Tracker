import os
from dataclasses import dataclass


REGION = "eu"
DEFAULT_POLL_INTERVAL_SECONDS = 3600
PVP_RULESET_ID = 1
PVP_ALLIANCE_AUCTION_HOUSE_ID = 110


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
