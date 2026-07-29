"""
Turns a list of active-listing comps (from ebay_client.search_active_listings)
into a recommended listing price.

Strategy, in plain terms:
- Look at the landed price (item price + shipping) of the cheapest
  comparable active listings — that's what a buyer actually compares
  your listing against.
- Recommend undercutting the cheapest by a small margin, but anchor
  off a small basket of the lowest listings (not just #1) so one
  outlier/mispriced listing doesn't distort the number.
"""

from dataclasses import dataclass


@dataclass
class PriceRecommendation:
    recommended_price: float
    cheapest_total: float
    basket_median_total: float
    basket_size: int
    undercut_amount: float
    warning: str | None


def recommend_price(
    comps: list[dict],
    undercut_amount: float = 0.50,
    basket_size: int = 5,
    min_price: float = 0.99,
) -> PriceRecommendation:
    """
    comps: list of dicts as returned by search_active_listings, already
           sorted by total_price ascending.
    undercut_amount: flat dollar amount to undercut the cheapest comp by.
    basket_size: how many of the cheapest comps to use for the median
                 sanity-check figure (helps flag if #1 is an outlier).
    min_price: floor so undercutting never recommends a silly number.
    """
    if not comps:
        return PriceRecommendation(
            recommended_price=0.0,
            cheapest_total=0.0,
            basket_median_total=0.0,
            basket_size=0,
            undercut_amount=undercut_amount,
            warning="No active comparable listings found for this search.",
        )

    cheapest_total = comps[0]["total_price"]
    basket = comps[:basket_size]
    basket_totals = sorted(c["total_price"] for c in basket)
    mid = len(basket_totals) // 2
    if len(basket_totals) % 2 == 0 and len(basket_totals) > 1:
        basket_median = (basket_totals[mid - 1] + basket_totals[mid]) / 2
    else:
        basket_median = basket_totals[mid]

    warning = None
    if cheapest_total < basket_median * 0.6:
        warning = (
            "The single cheapest listing is far below the rest of the field — "
            "likely a mispriced, damaged, or low-grade listing. Consider anchoring "
            "off the median instead of the absolute cheapest."
        )

    recommended = round(max(cheapest_total - undercut_amount, min_price), 2)

    return PriceRecommendation(
        recommended_price=recommended,
        cheapest_total=cheapest_total,
        basket_median_total=round(basket_median, 2),
        basket_size=len(basket),
        undercut_amount=undercut_amount,
        warning=warning,
    )
