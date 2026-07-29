"""
Thin wrapper around eBay's Browse API for pulling active Buy It Now
listings and computing landed price (item price + shipping).

Note: eBay decommissioned the Finding API's findCompletedItems call
(Feb 2025), and the Marketplace Insights API that replaced it is
restricted to approved enterprise partners. There is currently no
compliant API path for individual/small developers to pull sold
comps programmatically. This module only covers active/live listing
data, which the Browse API fully supports.
"""

import base64
import os
import time
from urllib.parse import quote

import requests

EBAY_ENV = os.environ.get("EBAY_ENV", "production")  # "production" or "sandbox"

if EBAY_ENV == "sandbox":
    OAUTH_URL = "https://api.sandbox.ebay.com/identity/v1/oauth2/token"
    BROWSE_URL = "https://api.sandbox.ebay.com/buy/browse/v1/item_summary/search"
    ITEM_URL = "https://api.sandbox.ebay.com/buy/browse/v1/item"
else:
    OAUTH_URL = "https://api.ebay.com/identity/v1/oauth2/token"
    BROWSE_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
    ITEM_URL = "https://api.ebay.com/buy/browse/v1/item"

SCOPE = "https://api.ebay.com/oauth/api_scope"

# Fallback shipping estimate for listings where eBay never gives us a
# resolved cost (calculated shipping the API can't compute, even via the
# per-item detail call). Based on typical seller behavior: eBay Standard
# Envelope tops out at $20 of declared value, so anything priced above
# that is assumed to ship via USPS Ground Advantage instead.
ASSUMED_SHIPPING_THRESHOLD = 20.00
ASSUMED_SHIPPING_UNDER_THRESHOLD = 1.36  # eBay Standard Envelope
ASSUMED_SHIPPING_OVER_THRESHOLD = 5.40  # USPS Ground Advantage

_token_cache = {"access_token": None, "expires_at": 0}


class EbayAuthError(Exception):
    pass


class EbayApiError(Exception):
    pass


def get_app_token() -> str:
    """
    Get (and cache) an Application access token via the client_credentials
    grant. This is the correct flow for browsing public listing data —
    no user login/consent is needed for this use case.
    """
    now = time.time()
    if _token_cache["access_token"] and now < _token_cache["expires_at"] - 60:
        return _token_cache["access_token"]

    client_id = os.environ.get("EBAY_CLIENT_ID")
    client_secret = os.environ.get("EBAY_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise EbayAuthError(
            "Missing EBAY_CLIENT_ID / EBAY_CLIENT_SECRET environment variables. "
            "Get these from developer.ebay.com under your app's keys."
        )

    credentials = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    headers = {
        "Authorization": f"Basic {credentials}",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    data = {"grant_type": "client_credentials", "scope": SCOPE}

    resp = requests.post(OAUTH_URL, headers=headers, data=data, timeout=15)
    if resp.status_code != 200:
        raise EbayAuthError(f"OAuth token request failed ({resp.status_code}): {resp.text}")

    payload = resp.json()
    _token_cache["access_token"] = payload["access_token"]
    _token_cache["expires_at"] = now + payload.get("expires_in", 7200)
    return _token_cache["access_token"]


def _title_matches_query(title: str, query: str) -> bool:
    """
    eBay's Browse API `q` param matches listings that overlap on *some*
    of the query's words, not all of them — so a search for a specific
    parallel/variant can pull in unrelated listings for the same player
    that don't actually mention that variant. Require every query word
    to appear somewhere in the title as a cheap relevance filter.
    """
    title_lower = (title or "").lower()
    return all(word in title_lower for word in query.lower().split())


def _extract_shipping(shipping_options: list[dict]) -> tuple[float, bool]:
    """
    Given an item's shippingOptions array, return (shipping_cost, shipping_known).
    shipping_known is False when eBay didn't include a resolved cost — usually
    calculated shipping without enough location context, or freight/local
    pickup only.
    """
    if not shipping_options:
        return 0.0, False
    cost = shipping_options[0].get("shippingCost")
    if cost is None:
        return 0.0, False
    return float(cost.get("value", 0)), True


def _resolve_calculated_shipping(item_id: str, zip_code: str | None) -> tuple[float, bool]:
    """
    Fetch the single-item detail endpoint for `item_id` and re-check its
    shippingOptions. The item_summary/search endpoint often can't compute
    calculated shipping even with a zip context header, but the per-item
    detail endpoint usually can. Falls back to (0.0, False) on any error —
    this is a best-effort refinement, not something a search should fail over.
    """
    try:
        token = get_app_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
        }
        if zip_code:
            headers["X-EBAY-C-ENDUSERCTX"] = f"contextualLocation=country=US,zip={zip_code}"
        url = f"{ITEM_URL}/{quote(item_id, safe='')}"
        resp = requests.get(url, headers=headers, timeout=15)
        if resp.status_code != 200:
            return 0.0, False
        return _extract_shipping(resp.json().get("shippingOptions", []))
    except requests.RequestException:
        return 0.0, False


def search_active_listings(
    query: str,
    zip_code: str | None = None,
    category_id: str | None = None,
    condition_ids: list[str] | None = None,
    limit: int = 50,
    resolve_shipping_for_top: int = 0,
):
    """
    Search current active Buy It Now listings for `query`.

    zip_code, if provided, is passed as the buyer's contextual location so
    the API can return calculated (not just flat-rate/free) shipping costs
    where the seller has calculated shipping enabled. Without it, listings
    using calculated shipping will come back with no shippingOptions and
    are flagged as such in the result.

    resolve_shipping_for_top: for this many of the cheapest-landed-price
    results, if shipping wasn't resolved from the search response, make a
    follow-up per-item API call to try to resolve it. Bounded to whatever
    you're actually going to display, since it costs one extra API call
    per unresolved listing.

    Any listing still lacking a resolved shipping cost after that (or all
    of them, if resolve_shipping_for_top is 0) gets a flat assumed cost
    instead: ASSUMED_SHIPPING_OVER_THRESHOLD for item_price above
    ASSUMED_SHIPPING_THRESHOLD, else ASSUMED_SHIPPING_UNDER_THRESHOLD.

    Returns a list of dicts: title, condition, item_price, shipping_cost,
    shipping_known (bool), shipping_estimated (bool), total_price, url,
    item_id, seller_username, seller_feedback_pct.
    """
    token = get_app_token()

    headers = {
        "Authorization": f"Bearer {token}",
        "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
    }
    if zip_code:
        headers["X-EBAY-C-ENDUSERCTX"] = f"contextualLocation=country=US,zip={zip_code}"

    filters = ["buyingOptions:{FIXED_PRICE}"]
    if condition_ids:
        joined = "|".join(condition_ids)
        filters.append(f"conditionIds:{{{joined}}}")

    params = {
        "q": query,
        "filter": ",".join(filters),
        "limit": str(limit),
        "sort": "price",
    }
    if category_id:
        params["category_ids"] = category_id

    resp = requests.get(BROWSE_URL, headers=headers, params=params, timeout=20)
    if resp.status_code != 200:
        raise EbayApiError(f"Browse API search failed ({resp.status_code}): {resp.text}")

    payload = resp.json()
    items = payload.get("itemSummaries", [])
    items = [item for item in items if _title_matches_query(item.get("title", ""), query)]

    results = []
    for item in items:
        item_price = float(item.get("price", {}).get("value", 0))
        shipping_cost, shipping_known = _extract_shipping(item.get("shippingOptions", []))

        results.append(
            {
                "item_id": item.get("itemId"),
                "title": item.get("title"),
                "condition": item.get("condition"),
                "item_price": item_price,
                "shipping_cost": shipping_cost,
                "shipping_known": shipping_known,
                "shipping_estimated": False,
                "total_price": item_price + shipping_cost,
                "url": item.get("itemWebUrl"),
                "seller_username": item.get("seller", {}).get("username"),
                "seller_feedback_pct": item.get("seller", {}).get("feedbackPercentage"),
                "image_url": item.get("image", {}).get("imageUrl"),
            }
        )

    # Sort by landed total price (price + shipping), not just item price,
    # since that's what actually determines who's "cheapest."
    results.sort(key=lambda r: r["total_price"])

    if resolve_shipping_for_top:
        for r in results[:resolve_shipping_for_top]:
            if r["shipping_known"]:
                continue
            shipping_cost, shipping_known = _resolve_calculated_shipping(r["item_id"], zip_code)
            if shipping_known:
                r["shipping_cost"] = shipping_cost
                r["shipping_known"] = True
                r["total_price"] = r["item_price"] + shipping_cost
        # Re-sort in case a resolved cost changed the order within the top slice.
        results.sort(key=lambda r: r["total_price"])

    # Anything still unresolved (never attempted, or the detail call also
    # came back empty) falls back to a flat estimate rather than showing
    # a blank/misleading landed price.
    for r in results:
        if r["shipping_known"]:
            continue
        r["shipping_cost"] = (
            ASSUMED_SHIPPING_OVER_THRESHOLD
            if r["item_price"] > ASSUMED_SHIPPING_THRESHOLD
            else ASSUMED_SHIPPING_UNDER_THRESHOLD
        )
        r["shipping_estimated"] = True
        r["total_price"] = r["item_price"] + r["shipping_cost"]
    results.sort(key=lambda r: r["total_price"])

    return results
