# Colleqt Pricer

A local tool that searches eBay's live Buy It Now listings for a card,
computes the true landed price (item price + shipping) for each, and
recommends a listing price by undercutting the cheapest comparable
active listing.

## Important limitation, read this first

eBay decommissioned public API access to **sold/completed listings**
(the old `findCompletedItems` call, killed Feb 2025). Its replacement,
the Marketplace Insights API, is restricted to approved enterprise
partners — individual developer accounts are being turned down for
access as of 2026. There is no compliant way to pull sold comps
through the API right now.

This tool only automates the **active listing / Buy It Now** side.
For sold comps, pull them yourself from eBay Seller Hub → Research →
Sold, and weigh them alongside what this tool shows you. If eBay ever
opens Marketplace Insights access to smaller developers, this is the
one thing I'd wire in next — the `ebay_client.py` module is structured
so a `search_sold_listings()` function could sit right next to
`search_active_listings()` without touching anything else.

## Setup

1. **Get eBay API credentials** (you said you're already enrolled in
   eBay Developer Program):
   - Go to developer.ebay.com → My Account → Application Keys
   - You need a **Production** keyset (not sandbox) to search real
     listings: App ID (Client ID) and Cert ID (Client Secret)
   - No user OAuth/login flow is needed for this tool — it uses an
     Application token (client credentials grant), since browsing
     public listings doesn't require a signed-in eBay user

2. **Install dependencies:**
   ```bash
   cd ebay_price_tool
   python3 -m venv venv
   source venv/bin/activate        # Windows: venv\Scripts\activate
   pip install -r requirements.txt
   ```

3. **Configure credentials:**
   ```bash
   cp .env.example .env
   ```
   Edit `.env` and fill in `EBAY_CLIENT_ID` and `EBAY_CLIENT_SECRET`.
   Set `DEFAULT_ZIP` to your zip so shipping-cost estimates resolve
   for sellers using calculated shipping.

4. **Run it:**
   ```bash
   python3 app.py
   ```
   Open http://localhost:5000

## How the recommendation works

- Pulls up to 50 active Buy It Now listings matching your search
- Computes landed price (item price + shipping) per listing, since
  that's what a buyer actually compares against — a $40 listing with
  $8 shipping loses to a $45 listing with free shipping
- Sorts by landed price ascending
- Recommends: `(cheapest landed price) − (your undercut amount)`,
  floored at $0.99 so it never recommends something silly
- Cross-checks the cheapest listing against the median of the 5
  cheapest — if the #1 listing is wildly below the pack (likely
  damaged, misgraded, or a mispriced listing), it flags that so you
  don't anchor off a bad data point
- If you enter a cost basis, it shows your margin in dollars and %
  at the recommended price

## Files

- `ebay_client.py` — OAuth + Browse API search, returns normalized comp data
- `pricing.py` — pure pricing logic, no API calls, easy to unit test/tune
- `app.py` — Flask app tying it together
- `templates/index.html` — the one-page UI

## Notes on tuning

- `undercut` amount defaults to $0.50 flat — adjust per search in the
  UI, or change the default in `app.py`
- `basket_size` (how many cheapest comps to median-check against) is
  hardcoded to 5 in the call to `recommend_price()` in `app.py` —
  bump it if you want a wider sanity check
- Shipping costs marked "calc.?" in the results table mean eBay
  didn't return a fixed number for that listing — usually calculated
  shipping without enough location context, or local-pickup-only.
  Click through before trusting that landed price.

## Deploying later

This runs as a plain Flask app, so once you decide how thecolleqt.com
is hosted, it can go up as-is behind something like Gunicorn + nginx,
or on a platform like Render/Railway/Fly.io with almost no changes —
just keep the environment variables out of source control. Happy to
wire up the specific deployment once you know the target.
