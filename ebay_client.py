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

import requests

EBAY_ENV = os.environ.get("EBAY_ENV", "production")  # "production" or "sandbox"

if EBAY_ENV == "sandbox":
    OAUTH_URL = "https://api.sandbox.ebay.com/identity/v1/oauth2/token"
    BROWSE_URL = "https://api.sandbox.ebay.com/buy/browse/v1/item_summary/search"
else:
    OAUTH_URL = "https://api.ebay.com/identity/v1/oauth2/token"
    BROWSE_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"

SCOPE = "https://api.ebay.com/oauth/api_scope"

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


def search_active_listings(
    query: str,
    zip_code: str | None = None,
    category_id: str | None = None,
    condition_ids: list[str] | None = None,
    limit: int = 50,
):
    """
    Search current active Buy It Now listings for `query`.

    zip_code, if provided, is passed as the buyer's contextual location so
    the API can return calculated (not just flat-rate/free) shipping costs
    where the seller has calculated shipping enabled. Without it, listings
    using calculated shipping will come back with no shippingOptions and
    are flagged as such in the result.

    Returns a list of dicts: title, condition, item_price, shipping_cost,
    shipping_known (bool), total_price, url, item_id, seller_username,
    seller_feedback_pct.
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

    results = []
    for item in items:
        item_price = float(item.get("price", {}).get("value", 0))
        shipping_options = item.get("shippingOptions", [])

        shipping_cost = 0.0
        shipping_known = True
        if shipping_options:
            first = shipping_options[0]
            cost = first.get("shippingCost")
            if cost is not None:
                shipping_cost = float(cost.get("value", 0))
            else:
                shipping_known = False
        else:
            # No shippingOptions returned — usually calculated shipping
            # without a zip context, or freight/local pickup only.
            shipping_known = False

        results.append(
            {
                "item_id": item.get("itemId"),
                "title": item.get("title"),
                "condition": item.get("condition"),
                "item_price": item_price,
                "shipping_cost": shipping_cost,
                "shipping_known": shipping_known,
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
    return results
