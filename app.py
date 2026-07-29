import os

from dotenv import load_dotenv

load_dotenv()

from flask import Flask, render_template, request

from ebay_client import EbayApiError, EbayAuthError, search_active_listings
from pricing import recommend_price

app = Flask(__name__)


@app.route("/", methods=["GET", "POST"])
def index():
    context = {
        "query": "",
        "zip_code": os.environ.get("DEFAULT_ZIP", ""),
        "cost_basis": "",
        "undercut": "0.50",
        "comps": None,
        "recommendation": None,
        "error": None,
    }

    if request.method == "POST":
        query = request.form.get("query", "").strip()
        zip_code = request.form.get("zip_code", "").strip() or None
        undercut_raw = request.form.get("undercut", "0.50").strip()
        cost_basis_raw = request.form.get("cost_basis", "").strip()

        context["query"] = query
        context["zip_code"] = zip_code or ""
        context["undercut"] = undercut_raw
        context["cost_basis"] = cost_basis_raw

        try:
            undercut = float(undercut_raw) if undercut_raw else 0.50
        except ValueError:
            undercut = 0.50

        cost_basis = None
        if cost_basis_raw:
            try:
                cost_basis = float(cost_basis_raw)
            except ValueError:
                cost_basis = None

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

        context["comps"] = comps[:5]  # show top 5 cheapest landed price
        context["recommendation"] = recommend_price(
            comps, undercut_amount=undercut, cost_basis=cost_basis
        )

    return render_template("index.html", **context)


if __name__ == "__main__":
    app.run(debug=True, port=5000)
