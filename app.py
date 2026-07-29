import os
from dataclasses import asdict
from urllib.parse import quote_plus

from dotenv import load_dotenv

load_dotenv()

from flask import Flask, jsonify, render_template, request

from ebay_client import EbayApiError, EbayAuthError, search_active_listings
from pricing import recommend_price

app = Flask(__name__)


def build_sold_search_url(query: str) -> str:
    """
    Link to eBay's own sold/completed listings search for `query`. This
    isn't the Browse API (which can't return sold data) — it's just a
    plain link to the same search a buyer would run manually, per the
    README's "pull sold comps manually" workaround.
    """
    return (
        f"https://www.ebay.com/sch/i.html?_nkw={quote_plus(query)}"
        "&_sacat=0&_from=R40&rt=nc&LH_Sold=1&LH_Complete=1"
    )


@app.after_request
def add_cors_headers(response):
    # This only ever returns public eBay listing data, no auth/session state,
    # so a wide-open CORS policy is fine — lets thecolleqt.com (or any other
    # frontend) call it from a different origin without a matching backend.
    if request.path.startswith("/api/"):
        response.headers["Access-Control-Allow-Origin"] = "*"
    return response


@app.route("/", methods=["GET", "POST"])
def index():
    context = {
        "query": "",
        "zip_code": os.environ.get("DEFAULT_ZIP", ""),
        "undercut": "0.50",
        "comps": None,
        "recommendation": None,
        "error": None,
        "sold_search_url": None,
    }

    if request.method == "POST":
        query = request.form.get("query", "").strip()
        zip_code = request.form.get("zip_code", "").strip() or None
        undercut_raw = request.form.get("undercut", "0.50").strip()
    else:
        # Lets an external site link straight to a result, e.g.
        # /?q=2020+Prizm+Justin+Herbert+Silver, instead of only accepting
        # its own form POST.
        query = request.args.get("q", "").strip()
        zip_code = request.args.get("zip", "").strip() or None
        undercut_raw = request.args.get("undercut", "0.50").strip()

    if request.method == "POST" or query:
        context["query"] = query
        context["zip_code"] = zip_code or ""
        context["undercut"] = undercut_raw
        context["sold_search_url"] = build_sold_search_url(query) if query else None

        try:
            undercut = float(undercut_raw) if undercut_raw else 0.50
        except ValueError:
            undercut = 0.50

        if not query:
            context["error"] = "Enter a card to search."
            return render_template("index.html", **context)

        try:
            comps = search_active_listings(query=query, zip_code=zip_code, limit=50)
        except EbayAuthError as e:
            context["error"] = f"Auth error: {e}"
            return render_template("index.html", **context)
        except EbayApiError as e:
            context["error"] = f"eBay API error: {e}"
            return render_template("index.html", **context)

        context["comps"] = comps[:10]  # show top 10 cheapest landed price
        context["recommendation"] = recommend_price(comps, undercut_amount=undercut)

    return render_template("index.html", **context)


@app.route("/api/price", methods=["GET"])
def api_price():
    """
    JSON version of the same search + recommendation, for embedding the
    tool in another frontend (e.g. thecolleqt.com) that can't run this
    Flask app itself. Example: /api/price?q=2020+Prizm+Justin+Herbert+Silver
    """
    query = request.args.get("q", "").strip()
    if not query:
        return jsonify({"error": "Missing required 'q' query parameter."}), 400

    zip_code = request.args.get("zip", "").strip() or os.environ.get("DEFAULT_ZIP") or None

    undercut_raw = request.args.get("undercut", "0.50").strip()
    try:
        undercut = float(undercut_raw) if undercut_raw else 0.50
    except ValueError:
        undercut = 0.50

    try:
        comps = search_active_listings(query=query, zip_code=zip_code, limit=50)
    except EbayAuthError as e:
        return jsonify({"error": f"Auth error: {e}"}), 502
    except EbayApiError as e:
        return jsonify({"error": f"eBay API error: {e}"}), 502

    recommendation = recommend_price(comps, undercut_amount=undercut)

    return jsonify(
        {
            "query": query,
            "recommendation": asdict(recommendation),
            "comps": comps[:10],
            "sold_search_url": build_sold_search_url(query),
        }
    )


if __name__ == "__main__":
    app.run(debug=True, port=5050)
