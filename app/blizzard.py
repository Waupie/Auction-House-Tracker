import time

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from app.config import REGION


API_BASE_URL = "https://{}.api.blizzard.com".format(REGION)
OAUTH_URL = "https://oauth.battle.net/token"
NAMESPACE = "dynamic-forever-{}".format(REGION)
STATIC_NAMESPACE = "static-forever-{}".format(REGION)
LOCALE = "en_GB"
_TOKEN_CACHE = {"client_id": None, "token": None, "expires_at": 0}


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


def item_icon_url(session, item_id, token):
    response = session.get(
        API_BASE_URL + "/data/wow/media/item/{}".format(item_id),
        headers={"Authorization": "Bearer " + token},
        params={"namespace": STATIC_NAMESPACE},
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("Blizzard item media response was not an object.")

    assets = payload.get("assets")
    if not isinstance(assets, list):
        raise ValueError("Blizzard item media response has no assets list.")
    for asset in assets:
        if isinstance(asset, dict) and asset.get("key") == "icon":
            value = asset.get("value")
            if not isinstance(value, str) or not value.startswith("https://"):
                raise ValueError("Blizzard item media response has an invalid icon URL.")
            return value
    return None


def _item_category(payload, key):
    entry = payload.get(key)
    if entry is None:
        return None, None
    if not isinstance(entry, dict):
        raise ValueError("Blizzard item data has an invalid {}.".format(key))

    entry_id = entry.get("id")
    name = _localized_name(entry.get("name"))
    if (
        isinstance(entry_id, bool)
        or not isinstance(entry_id, int)
        or not name
    ):
        raise ValueError("Blizzard item data has an invalid {}.".format(key))
    return entry_id, name


def item_category(session, item_id, token):
    if isinstance(item_id, bool) or not isinstance(item_id, int) or item_id < 1:
        raise ValueError("Item ID must be a positive integer.")

    response = session.get(
        API_BASE_URL + "/data/wow/item/{}".format(item_id),
        headers={"Authorization": "Bearer " + token},
        params={"namespace": STATIC_NAMESPACE, "locale": LOCALE},
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("Blizzard item response was not an object.")

    item_name = _localized_name(payload.get("name"))
    if not item_name:
        raise ValueError("Blizzard item response has no valid item name.")
    item_class_id, item_class_name = _item_category(payload, "item_class")
    item_subclass_id, item_subclass_name = _item_category(
        payload, "item_subclass"
    )
    return {
        "item_name": item_name,
        "item_class_id": item_class_id,
        "item_class_name": item_class_name,
        "item_subclass_id": item_subclass_id,
        "item_subclass_name": item_subclass_name,
        "category_name": (
            item_subclass_name or item_class_name or "Uncategorized"
        ),
    }


def search_items(session, query, token):
    response = session.get(
        API_BASE_URL + "/data/wow/search/item",
        headers={"Authorization": "Bearer " + token},
        params={
            "namespace": STATIC_NAMESPACE,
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
