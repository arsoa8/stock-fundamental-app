import os
import time
import requests
import pandas as pd
import streamlit as st

st.set_page_config(
    page_title="US Stock Fundamental Research (SEC EDGAR)",
    page_icon="📊",
    layout="wide",
)

# --- SEC EDGAR Configuration ---
# You can override this in Streamlit Community Cloud -> App Settings -> Secrets:
# SEC_USER_AGENT = "MyStockResearchApp/1.0 (your-email@example.com)"
DEFAULT_UA = os.environ.get(
    "SEC_USER_AGENT",
    st.secrets.get("SEC_USER_AGENT", "StockResearchApp/1.0 (contact@example.com)")
    if hasattr(st, "secrets")
    else "StockResearchApp/1.0 (contact@example.com)",
)

HEADERS = {"User-Agent": DEFAULT_UA, "Accept-Encoding": "gzip, deflate"}

# Standard US-GAAP XBRL tag fallback lists
TAG_MAP = {
    "revenue": [
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "SalesRevenueGoodsNet",
    ],
    "cogs": [
        "CostOfRevenue",
        "CostOfGoodsAndServicesSold",
        "CostOfGoodsSold",
    ],
    "gross_profit": ["GrossProfit"],
    "sga": [
        "SellingGeneralAndAdministrativeExpense",
        "GeneralAndAdministrativeExpense",
        "SellingAndMarketingExpense",
    ],
    "rd": [
        "ResearchAndDevelopmentExpense",
        "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost",
    ],
    "operating_income": ["OperatingIncomeLoss"],
    "interest_expense": [
        "InterestExpense",
        "InterestExpenseDebt",
        "InterestAndDebtExpense",
    ],
    "income_tax": ["IncomeTaxExpenseBenefit"],
    "da": [
        "DepreciationDepletionAndAmortization",
        "DepreciationAndAmortization",
        "Depreciation",
    ],
    "net_income": ["NetIncomeLoss", "ProfitLoss"],
    "ocf": ["NetCashProvidedByUsedInOperatingActivities"],
    "icf": ["NetCashProvidedByUsedInInvestingActivities"],
    "fcf_fin": ["NetCashProvidedByUsedInFinancingActivities"],
    "capex": [
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PaymentsToAcquireProductiveAssets",
    ],
    "stock_issued": [
        "ProceedsFromIssuanceOfCommonStock",
        "ProceedsFromStockOptionsExercised",
    ],
    "buybacks": [
        "PaymentsForRepurchaseOfCommonStock",
        "PaymentsForRepurchaseOfEquity",
    ],
    "dividends": [
        "PaymentsOfDividendsCommonStock",
        "PaymentsOfDividends",
        "PaymentsOfOrdinaryDividends",
    ],
    "cash": [
        "CashAndCashEquivalentsAtCarryingValue",
        "CashCashEquivalentsAndShortTermInvestments",
    ],
    "current_assets": ["AssetsCurrent"],
    "current_liabilities": ["LiabilitiesCurrent"],
    "total_assets": ["Assets"],
    "total_equity": [
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ],
    "retained_earnings": ["RetainedEarningsAccumulatedDeficit"],
    "inventory": ["InventoryNet"],
    "ar": ["AccountsReceivableNetCurrent"],
    "ap": ["AccountsPayableCurrent"],
}


@st.cache_data(ttl=86400, show_spinner=False)
def get_ticker_cik_map() -> dict:
    """Fetch official SEC ticker -> 10-digit CIK mapping (cached 24h)."""
    url = "https://www.sec.gov/files/company_tickers.json"
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    data = r.json()
    return {
        item["ticker"].upper(): (str(item["cik_str"]).zfill(10), item["title"])
        for item in data.values()
    }


@st.cache_data(ttl=86400, show_spinner=False)
def get_company_facts(cik: str) -> dict:
    """Fetch SEC EDGAR XBRL companyfacts JSON (cached 24h)."""
    time.sleep(0.12)  # Respect SEC 10 req/sec guideline
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def _extract_entries(us_gaap: dict, tags: list, form_type: str) -> dict:
    """
    Extract period_end -> entry dict for a given form type ('10-K' or '10-Q').
    Prefers USD units and the most recently filed value for each period end.
    """
    by_end = {}
    for tag in tags:
        if tag not in us_gaap:
            continue
        units = us_gaap[tag].get("units", {})
        if "USD" not in units:
            continue
        for item in units["USD"]:
            if item.get("form") != form_type:
                continue
            # Filter quarterly flow items to ~3 months if start/end present
            end = item.get("end")
            if not end:
                continue
            start = item.get("start")
            if start:
                days = (pd.to_datetime(end) - pd.to_datetime(start)).days
                if form_type == "10-K" and not (340 <= days <= 385):
                    continue
                if form_type == "10-Q" and not (75 <= days <= 110):
                    continue
            prev = by_end.get(end)
            if prev is None or item.get("filed", "") > prev.get("filed", ""):
                by_end[end] = item
        if by_end:
            break
    return by_end


def get_annual_periods(facts: dict, n: int = 3) -> list[dict]:
    """Return the latest n annual (10-K) financial snapshots."""
    us_gaap = facts.get("facts", {}).get("us-gaap", {})
    rev_entries = _extract_entries(us_gaap, TAG_MAP["revenue"], "10-K")
    if not rev_entries:
        return []
    ends = sorted(rev_entries.keys(), reverse=True)[:n]
    return _build_snapshots(us_gaap, ends, "10-K", "FY")


def get_quarterly_periods(facts: dict, n: int = 2) -> list[dict]:
    """Return the latest n quarterly (10-Q) financial snapshots."""
    us_gaap = facts.get("facts", {}).get("us-gaap", {})
    rev_entries = _extract_entries(us_gaap, TAG_MAP["revenue"], "10-Q")
    if not rev_entries:
        return []
    ends = sorted(rev_entries.keys(), reverse=True)[:n]
    return _build_snapshots(us_gaap, ends, "10-Q", "Q")


def _build_snapshots(us_gaap: dict, ends: list[str], form_type: str, label_prefix: str) -> list[dict]:
    extracted = {k: _extract_entries(us_gaap, tags, form_type) for k, tags in TAG_MAP.items()}
    snapshots = []
    for end in sorted(ends):
        snap = {"period": f"{end[:7]}:{label_prefix}", "end": end, "form": form_type}
        accn = extracted["revenue"].get(end, {}).get("accn")
        snap["accn"] = accn
        for k, data_map in extracted.items():
            entry = data_map.get(end)
            snap[k] = float(entry["val"]) if entry and entry.get("val") is not None else 0.0
        # Derived metrics
        if snap["gross_profit"] == 0 and snap["revenue"] and snap["cogs"]:
            snap["gross_profit"] = snap["revenue"] - snap["cogs"]
        snap["ebitda"] = snap["operating_income"] + snap["da"]
        snap["fcf"] = snap["ocf"] - abs(snap["capex"])
        snap["payout_ratio"] = (
            (abs(snap["dividends"]) / snap["net_income"] * 100.0)
            if snap["net_income"] > 0
            else None
        )
        # Cash Conversion Cycle (annualized days basis)
        days_basis = 365.0 if form_type == "10-K" else 91.25
        snap["dio"] = (snap["inventory"] / snap["cogs"] * days_basis) if snap["cogs"] > 0 else 0.0
        snap["dso"] = (snap["ar"] / snap["revenue"] * days_basis) if snap["revenue"] > 0 else 0.0
        snap["dpo"] = (snap["ap"] / snap["cogs"] * days_basis) if snap["cogs"] > 0 else 0.0
        snap["ccc"] = snap["dio"] + snap["dso"] - snap["dpo"]
        # DuPont Framework
        rev = snap["revenue"]
        assets = snap["total_assets"]
        equity = snap["total_equity"]
        snap["dp_prof"] = (snap["net_income"] / rev) if rev else 0.0
        snap["dp_eff"] = (rev / assets) if assets else 0.0
        snap["dp_lev"] = (assets / equity) if equity else 0.0
        snap["dp_roe"] = snap["dp_prof"] * snap["dp_eff"] * snap["dp_lev"]
        # Review Points
        snap["current_ratio"] = (
            snap["current_assets"] / snap["current_liabilities"]
            if snap["current_liabilities"]
            else 0.0
        )
        snap["re_to_eq"] = (
            snap["retained_earnings"] / snap["total_equity"] * 100.0
            if snap["total_equity"]
            else 0.0
        )
        snap["equity_ratio"] = (
            snap["total_equity"] / snap["total_assets"] * 100.0
            if snap["total_assets"]
            else 0.0
        )
        snap["ocf_margin"] = (snap["ocf"] / snap["revenue"] * 100.0) if snap["revenue"] else 0.0
        snap["gross_margin"] = (
            snap["gross_profit"] / snap["revenue"] * 100.0 if snap["revenue"] else 0.0
        )
        snap["rd_to_opinc"] = (
            snap["rd"] / snap["operating_income"] * 100.0
            if snap["operating_income"] > 0
            else 0.0
        )
        snapshots.append(snap)
    return snapshots


def fmt_m(val: float) -> str:
    if val == 0:
        return "$0"
    m = val / 1e6
    if abs(m) >= 1:
        return f"${m:,.0f}m"
    return f"${val / 1e3:,.0f}k"


def fmt_pct_amt(val: float, rev: float) -> str:
    pct = (val / rev * 100.0) if rev else 0.0
    return f"{pct:.1f}% ({fmt_m(val)})"


def sec_link(cik: str, accn: str | None) -> str:
    if not accn:
        return f"https://www.sec.gov/edgar/browse/?CIK={cik}"
    accn_nodash = accn.replace("-", "")
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accn_nodash}/"


def build_comparison_table(cols: list[tuple[str, str, dict]]) -> dict[str, pd.DataFrame]:
    """Build Income Statement, Cash Flow, CCC, and DuPont tables for side-by-side columns."""
    col_names = [f"{t} ({s['period']})" for t, _, s in cols]

    is_rows = [
        ("Revenue", lambda s: fmt_pct_amt(s["revenue"], s["revenue"])),
        ("COGS", lambda s: fmt_pct_amt(s["cogs"], s["revenue"])),
        ("Gross Profit", lambda s: fmt_pct_amt(s["gross_profit"], s["revenue"])),
        ("SG&A", lambda s: fmt_pct_amt(s["sga"], s["revenue"])),
        ("R&D Expense", lambda s: fmt_pct_amt(s["rd"], s["revenue"])),
        ("Operating Income", lambda s: fmt_pct_amt(s["operating_income"], s["revenue"])),
        ("EBITDA", lambda s: fmt_pct_amt(s["ebitda"], s["revenue"])),
        ("Interest Expense", lambda s: fmt_pct_amt(s["interest_expense"], s["revenue"])),
        ("Income Tax", lambda s: fmt_pct_amt(s["income_tax"], s["revenue"])),
        ("Depr. & Amort.", lambda s: fmt_pct_amt(s["da"], s["revenue"])),
        ("Net Income", lambda s: fmt_pct_amt(s["net_income"], s["revenue"])),
    ]

    cf_rows = [
        ("Operating Cashflow", lambda s: fmt_m(s["ocf"])),
        ("Investing Cashflow", lambda s: fmt_m(s["icf"])),
        ("Financing Cashflow", lambda s: fmt_m(s["fcf_fin"])),
        ("Common Stock Issued", lambda s: fmt_m(s["stock_issued"])),
        ("Common Stock Repurchased", lambda s: fmt_m(s["buybacks"])),
        ("Dividend Paid", lambda s: fmt_m(s["dividends"])),
        ("Ending Cash", lambda s: fmt_m(s["cash"])),
        ("Free Cashflow", lambda s: fmt_m(s["fcf"])),
        ("Dividend Payout Ratio", lambda s: f"{s['payout_ratio']:.1f}%" if s["payout_ratio"] is not None else "n/a"),
    ]

    ccc_rows = [
        ("Days Inventory (DIO)", lambda s: f"{s['dio']:.1f} days"),
        ("Days Sales in AR (DSO)", lambda s: f"{s['dso']:.1f} days"),
        ("Days Purchases Outstanding (DPO)", lambda s: f"{s['dpo']:.1f} days"),
        ("Cash Conversion Cycle", lambda s: f"{s['ccc']:.1f} days"),
    ]

    dupont_rows = [
        ("Profitability (NI / Rev)", lambda s: f"{s['dp_prof']:.2f} x"),
        ("Efficiency (Rev / Assets)", lambda s: f"{s['dp_eff']:.2f} x"),
        ("Leverage (Assets / Equity)", lambda s: f"{s['dp_lev']:.2f} x"),
        ("Return On Equity (ROE)", lambda s: f"{s['dp_roe']:.2f} x"),
    ]

    def to_df(rows):
        data = {name: [fn(s) for _, _, s in cols] for name, fn in rows}
        return pd.DataFrame.from_dict(data, orient="index", columns=col_names)

    return {
        "Income Statement": to_df(is_rows),
        "Cash Flow": to_df(cf_rows),
        "Cash Conversion Cycle": to_df(ccc_rows),
        "DuPont Framework": to_df(dupont_rows),
    }


# --- UI Layout ---
st.title("📊 US Stock Fundamental Research")
st.caption("Powered by official SEC EDGAR XBRL filings (free `data.sec.gov` API, cached 24h).")

mode = st.radio(
    "Comparison Mode",
    ["Single Company (3 FY + 2 Recent Quarters)", "Compare Same-Sector Peers (Latest FY)"],
    horizontal=True,
)

try:
    ticker_map = get_ticker_cik_map()
except Exception as e:
    st.error(f"Could not load SEC ticker list: {e}")
    st.stop()

if mode == "Single Company (3 FY + 2 Recent Quarters)":
    ticker = st.text_input("Enter US Ticker Symbol", value="NVDA").strip().upper()
    if ticker not in ticker_map:
        st.warning(f"Ticker '{ticker}' not found in SEC EDGAR database.")
        st.stop()
    cik, comp_name = ticker_map[ticker]
    with st.spinner(f"Fetching official SEC filings for {ticker} ({comp_name})..."):
        facts = get_company_facts(cik)
        annuals = get_annual_periods(facts, n=3)
        quarters = get_quarterly_periods(facts, n=2)
    cols = [(ticker, cik, s) for s in annuals] + [(ticker, cik, s) for s in quarters]
    review_target = (ticker, cik, comp_name, annuals)
else:
    raw = st.text_input(
        "Enter up to 5 US Tickers (comma-separated)",
        value="NVDA, AMD, MU",
    )
    tickers = [t.strip().upper() for t in raw.split(",") if t.strip()][:5]
    cols = []
    review_target = None
    for t in tickers:
        if t not in ticker_map:
            st.warning(f"Skipping unknown ticker: {t}")
            continue
        cik, comp_name = ticker_map[t]
        with st.spinner(f"Fetching {t}..."):
            facts = get_company_facts(cik)
            ann = get_annual_periods(facts, n=3)
        if ann:
            cols.append((t, cik, ann[-1]))
            if review_target is None:
                review_target = (t, cik, comp_name, ann)

if not cols:
    st.info("No financial statements found for the selected ticker(s).")
    st.stop()

tab1, tab2 = st.tabs(["Side-by-Side Statements", "Hanako Review Points (3Y)"])

with tab1:
    st.subheader("Official SEC Filing Links")
    link_cols = st.columns(len(cols))
    for i, (t, cik, s) in enumerate(cols):
        with link_cols[i]:
            st.markdown(f"**{t}** · `{s['period']}` · [SEC Filing]({sec_link(cik, s['accn'])})")

    tables = build_comparison_table(cols)
    for title, df in tables.items():
        st.markdown(f"### {title}")
        st.dataframe(df, use_container_width=True)

with tab2:
    if review_target:
        t, cik, comp_name, ann = review_target
        st.subheader(f"Review Points — {t} ({comp_name})")
        ann_rev = list(reversed(ann))  # Latest first, matching class tool

        def badge(val, pass_th, exc_th=None):
            if exc_th is not None and val >= exc_th:
                return "🟢 Excellent"
            if val >= pass_th:
                return "🟢 Pass"
            return "🟡 Watch"

        # 1. Current Ratio
        st.markdown("#### 1. Current Ratio (流動性比率 = Current Assets / Current Liabilities)")
        st.caption("Recommended: **≥ 1.2** (check Quick Ratio if inventory is large).")
        st.dataframe(
            pd.DataFrame([
                {
                    "Source": s["end"][:7],
                    "Current Assets": fmt_m(s["current_assets"]),
                    "Current Liabilities": fmt_m(s["current_liabilities"]),
                    "Ratio": f"{s['current_ratio']:.2f}",
                    "Check": badge(s["current_ratio"], 1.2),
                }
                for s in ann_rev
            ]),
            hide_index=True,
            use_container_width=True,
        )

        # 2. Retained Earnings / Total Equity
        st.markdown("#### 2. Retained Earnings / Total Equity")
        st.caption("Higher = stronger self-funding power. Best compared against sector peers.")
        st.dataframe(
            pd.DataFrame([
                {
                    "Source": s["end"][:7],
                    "Retained Earnings": fmt_m(s["retained_earnings"]),
                    "Total Equity": fmt_m(s["total_equity"]),
                    "Ratio": f"{s['re_to_eq']:.1f}%",
                }
                for s in ann_rev
            ]),
            hide_index=True,
            use_container_width=True,
        )

        # 3. Equity Ratio
        st.markdown("#### 3. Equity Ratio (自己資本率 = Total Equity / Total Assets)")
        st.caption("Recommended: **≥ 10% Pass**, **≥ 20% Excellent**.")
        st.dataframe(
            pd.DataFrame([
                {
                    "Source": s["end"][:7],
                    "Total Equity": fmt_m(s["total_equity"]),
                    "Total Assets": fmt_m(s["total_assets"]),
                    "Ratio": f"{s['equity_ratio']:.1f}%",
                    "Check": badge(s["equity_ratio"], 10.0, 20.0),
                }
                for s in ann_rev
            ]),
            hide_index=True,
            use_container_width=True,
        )

        # 4. Operating Cashflow Margin
        st.markdown("#### 4. Operating Cashflow Margin (Op CF / Total Revenue)")
        st.dataframe(
            pd.DataFrame([
                {
                    "Source": s["end"][:7],
                    "Op Cashflow": fmt_m(s["ocf"]),
                    "Net Income": fmt_m(s["net_income"]),
                    "Op CF - Net Income": fmt_m(s["ocf"] - s["net_income"]),
                    "Revenue": fmt_m(s["revenue"]),
                    "Ratio": f"{s['ocf_margin']:.2f}%",
                }
                for s in ann_rev
            ]),
            hide_index=True,
            use_container_width=True,
        )

        # 5. Share Buybacks & Dividends
        st.markdown("#### 5. Share Buybacks & Dividends (自社株買い / 配当)")
        st.dataframe(
            pd.DataFrame([
                {
                    "Source": s["end"][:7],
                    "Common Stock Repurchased": fmt_m(s["buybacks"]),
                    "Dividends Paid": fmt_m(s["dividends"]),
                    "Net Income": fmt_m(s["net_income"]),
                    "Div Payout Ratio": f"{s['payout_ratio']:.2f}%" if s["payout_ratio"] is not None else "n/a",
                }
                for s in ann_rev
            ]),
            hide_index=True,
            use_container_width=True,
        )

        # 6. MB-10 Gross Profit Margin
        st.markdown("#### 6. MB-10: Gross Profit Margin ((Revenue - COGS) / Revenue)")
        st.caption("High margin suggests pricing power. Watch R&D and SG&A burden.")
        st.dataframe(
            pd.DataFrame([
                {
                    "Source": s["end"][:7],
                    "Revenue": fmt_m(s["revenue"]),
                    "COGS": fmt_m(s["cogs"]),
                    "Ratio": f"{s['gross_margin']:.1f}%",
                    "R&D": fmt_m(s["rd"]),
                    "SG&A": fmt_m(s["sga"]),
                }
                for s in ann_rev
            ]),
            hide_index=True,
            use_container_width=True,
        )

        # 7. MB-13 R&D / Operating Income
        st.markdown("#### 7. MB-13: R&D Expense / Operating Income")
        st.caption("High R&D signals fierce competition / obsolescence risk. Some companies fold R&D into COGS.")
        st.dataframe(
            pd.DataFrame([
                {
                    "Source": s["end"][:7],
                    "R&D Expense": fmt_m(s["rd"]),
                    "Operating Income": fmt_m(s["operating_income"]),
                    "Ratio": f"{s['rd_to_opinc']:.1f}%",
                    "Inventory": fmt_m(s["inventory"]),
                }
                for s in ann_rev
            ]),
            hide_index=True,
            use_container_width=True,
        )

st.divider()
st.caption("Educational research tool only — not financial advice. Data fetched from official SEC EDGAR filings.")
