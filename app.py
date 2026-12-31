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
# Override in Streamlit Community Cloud -> App Settings -> Secrets:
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
    "total_liabilities": ["Liabilities"],
    "total_equity": [
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ],
    "retained_earnings": ["RetainedEarningsAccumulatedDeficit"],
    "inventory": ["InventoryNet"],
    "ar": ["AccountsReceivableNetCurrent"],
    "ap": ["AccountsPayableCurrent"],
}

# Cash flow & D&A line items that SEC 10-Q filings report cumulatively (YTD)
YTD_FLOW_KEYS = {
    "ocf",
    "icf",
    "fcf_fin",
    "capex",
    "stock_issued",
    "buybacks",
    "dividends",
    "da",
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


def _extract_entries(us_gaap: dict, tags: list, form_type: str, allow_ytd: bool = False) -> dict:
    """
    Merge entries across ALL fallback XBRL tags so companies that switched tags
    between years keep their full historical timeline up to the latest filing.
    For 10-Q items where allow_ytd=True (Cash Flow & D&A), store cumulative YTD
    entries (3m, 6m, 9m) so we can compute standalone 3-month quarters by subtraction.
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
            end = item.get("end")
            if not end:
                continue
            start = item.get("start")
            days = None
            if start:
                days = (pd.to_datetime(end) - pd.to_datetime(start)).days
                if form_type == "10-K" and not (340 <= days <= 385):
                    continue
                if form_type == "10-Q":
                    if allow_ytd:
                        # Keep Q1 (~90d), Q2 YTD (~180d), Q3 YTD (~270d)
                        if not (75 <= days <= 290):
                            continue
                    else:
                        if not (75 <= days <= 110):
                            continue
            item_copy = dict(item)
            item_copy["_days"] = days
            prev = by_end.get(end)
            if prev is None:
                by_end[end] = item_copy
            else:
                prev_days = prev.get("_days") or 0
                cur_days = days or 0
                if form_type == "10-Q" and allow_ytd and cur_days > prev_days + 20:
                    by_end[end] = item_copy
                elif cur_days >= prev_days - 20 and item_copy.get("filed", "") > prev.get("filed", ""):
                    by_end[end] = item_copy
    return by_end


def _standalone_q_value(data_map: dict, end: str) -> float:
    """
    Convert a 10-Q cumulative YTD value (Q2 ~180d, Q3 ~270d) into a
    standalone 3-month quarter value by subtracting the prior quarter's YTD
    with the same fiscal start date.
    """
    entry = data_map.get(end)
    if not entry or entry.get("val") is None:
        return 0.0
    val = float(entry["val"])
    days = entry.get("_days")
    start = entry.get("start")
    if days is None or start is None or days <= 110:
        return val

    candidates = [
        (p_end, p_entry)
        for p_end, p_entry in data_map.items()
        if p_end < end
        and p_entry.get("start") == start
        and p_entry.get("_days") is not None
        and 45 <= (days - p_entry["_days"]) <= 120
    ]
    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        prev_val = float(candidates[0][1]["val"])
        return val - prev_val
    return val


def _format_period_label(end: str, form_type: str, rev_entry: dict | None, fy_end_month: int | None = None) -> str:
    """
    Compute the TRUE fiscal year and quarter directly from the period's own `end` date
    (NOT from SEC's `fy` field, which reflects the *filing* year and causes comparative
    prior-year numbers inside a 2026 10-K/10-Q to all be mislabeled as FY2026 / FY2027).
    """
    year = int(end[:4])
    month = int(end[5:7])
    ym = end[:7]

    if fy_end_month is None:
        fy_end_month = 12

    # If the company's fiscal year ends in Jan–May (e.g. NVDA ends in Jan),
    # then a period ending after fy_end_month belongs to fiscal year (year + 1).
    if fy_end_month == 12:
        calc_fy = year
    else:
        calc_fy = year if month <= fy_end_month else year + 1

    if form_type == "10-K":
        return f"FY{calc_fy} ({ym})"

    # Quarter number (1..4) relative to fiscal year end month
    months_since_fy_end = (month - fy_end_month - 1) % 12 + 1
    calc_q = (months_since_fy_end - 1) // 3 + 1
    return f"FY{calc_fy} Q{calc_q} ({ym})"


def _build_snapshot(extracted: dict, end: str, form_type: str, fy_end_month: int | None = None) -> dict:
    rev_entry = extracted["revenue"].get(end, {})
    label = _format_period_label(end, form_type, rev_entry, fy_end_month)
    snap = {"period": label, "end": end, "form": form_type}
    snap["accn"] = rev_entry.get("accn")

    for k, data_map in extracted.items():
        if form_type == "10-Q" and k in YTD_FLOW_KEYS:
            snap[k] = _standalone_q_value(data_map, end)
        else:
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

    # Cash Conversion Cycle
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

    # Solvency, Liquidity & ROA Metrics
    quick_assets = snap["cash"] + snap["ar"]
    snap["quick_ratio"] = (
        quick_assets / snap["current_liabilities"]
        if snap["current_liabilities"]
        else 0.0
    )
    snap["tie"] = (
        snap["operating_income"] / abs(snap["interest_expense"])
        if snap["interest_expense"] != 0
        else None
    )
    total_liab = snap["total_liabilities"] if snap["total_liabilities"] else (snap["total_assets"] - snap["total_equity"])
    snap["liab_to_eq"] = (total_liab / snap["total_equity"]) if snap["total_equity"] else 0.0
    snap["roa"] = (snap["net_income"] / snap["total_assets"] * 100.0) if snap["total_assets"] else 0.0
    return snap


def get_all_periods(facts: dict) -> dict[str, dict]:
    """
    Return a dict mapping accurate Date&Type label (e.g. 'FY2026 (2026-01)',
    'FY2027 Q3 (2026-10)') to its full financial snapshot, sorted newest first.
    """
    us_gaap = facts.get("facts", {}).get("us-gaap", {})
    ext_k = {k: _extract_entries(us_gaap, tags, "10-K", allow_ytd=False) for k, tags in TAG_MAP.items()}
    ext_q = {
        k: _extract_entries(us_gaap, tags, "10-Q", allow_ytd=(k in YTD_FLOW_KEYS))
        for k, tags in TAG_MAP.items()
    }

    # Infer company's fiscal year-end month from its most recent 10-K period end
    k_ends = sorted(ext_k["revenue"].keys(), reverse=True)
    fy_end_month = int(k_ends[0][5:7]) if k_ends else 12

    items = []
    for end in ext_k["revenue"].keys():
        snap = _build_snapshot(ext_k, end, "10-K", fy_end_month)
        items.append((end, snap["period"], snap))
    for end in ext_q["revenue"].keys():
        snap = _build_snapshot(ext_q, end, "10-Q", fy_end_month)
        items.append((end, snap["period"], snap))

    items.sort(key=lambda x: x[0], reverse=True)
    return {label: snap for _, label, snap in items}


def fmt_m(val: float) -> str:
    if val == 0:
        return "$0"
    m = val / 1e6
    if abs(m) >= 1:
        return f"${m:,.0f}m"
    return f"${val / 1e3:,.0f}k"


def fmt_pct_amt(val: float, rev: float) -> str:
    pct = (val / rev * 100.0) if rev else 0.0
    return f"{fmt_m(val)} ({pct:.1f}%)"


def sec_link(cik: str, accn: str | None) -> str:
    if not accn:
        return f"https://www.sec.gov/edgar/browse/?CIK={cik}"
    accn_nodash = accn.replace("-", "")
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accn_nodash}/"


def _make_unique_names(names: list[str]) -> list[str]:
    """Ensure DataFrame column names are always unique so Arrow/Streamlit never crashes."""
    counts = {}
    unique = []
    for name in names:
        if name not in counts:
            counts[name] = 1
            unique.append(name)
        else:
            counts[name] += 1
            unique.append(f"{name} ({counts[name]})")
    return unique


def build_comparison_table(cols: list[tuple[str, str, dict]]) -> dict[str, pd.DataFrame]:
    """Build Income Statement, Cash Flow, CCC, and DuPont tables for side-by-side columns."""
    raw_names = [f"{t} ({s['period']})" for t, _, s in cols]
    col_names = _make_unique_names(raw_names)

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
    ["Single Company (Select up to 5 Periods)", "Compare Same-Sector Peers (Choose Ticker & Date/Type)"],
    horizontal=True,
)

try:
    ticker_map = get_ticker_cik_map()
except Exception as e:
    st.error(f"Could not load SEC ticker list: {e}")
    st.stop()

cols = []
review_target = None

if mode == "Single Company (Select up to 5 Periods)":
    ticker = st.text_input("Enter US Ticker Symbol", value="NVDA").strip().upper()
    if ticker not in ticker_map:
        st.warning(f"Ticker '{ticker}' not found in SEC EDGAR database.")
        st.stop()
    cik, comp_name = ticker_map[ticker]
    with st.spinner(f"Fetching official SEC filings for {ticker} ({comp_name})..."):
        facts = get_company_facts(cik)
        all_periods = get_all_periods(facts)

    labels = list(all_periods.keys())
    fy_labels = [l for l in labels if all_periods[l]["form"] == "10-K"]
    q_labels = [l for l in labels if all_periods[l]["form"] == "10-Q"]

    options_with_none = ["None"] + labels
    defaults = list(reversed(fy_labels[:3])) + list(reversed(q_labels[:2]))
    defaults = (defaults + [l for l in labels if l not in defaults])[:5]

    st.markdown("**Date & Type** — Choose any 10-K (`FY`) or 10-Q (`Q`) filing, or select `None` to hide a column:")
    sel_cols = st.columns(5)
    for i in range(5):
        with sel_cols[i]:
            default_label = defaults[i] if i < len(defaults) else "None"
            default_idx = options_with_none.index(default_label) if default_label in options_with_none else 0
            chosen = st.selectbox(
                f"Col {i + 1}",
                options=options_with_none,
                index=default_idx,
                key=f"single_col_{ticker}_{i}",
            )
            if chosen != "None":
                cols.append((ticker, cik, all_periods[chosen]))

    review_target = (ticker, cik, comp_name, [all_periods[l] for l in fy_labels[:3]])

else:
    raw = st.text_input(
        "Enter up to 5 US Tickers (comma-separated)",
        value="NVDA, AMD, MU",
    )
    tickers = [t.strip().upper() for t in raw.split(",") if t.strip()][:5]
    if tickers:
        sel_cols = st.columns(len(tickers))
        for i, t in enumerate(tickers):
            if t not in ticker_map:
                with sel_cols[i]:
                    st.warning(f"Unknown: {t}")
                continue
            cik, comp_name = ticker_map[t]
            with st.spinner(f"Fetching {t}..."):
                facts = get_company_facts(cik)
                all_periods = get_all_periods(facts)
            labels = list(all_periods.keys())
            fy_labels = [l for l in labels if all_periods[l]["form"] == "10-K"]
            options_with_none = ["None"] + labels
            default_label = fy_labels[0] if fy_labels else (labels[0] if labels else "None")
            default_idx = options_with_none.index(default_label)
            with sel_cols[i]:
                chosen = st.selectbox(
                    f"{t} (Date & Type)",
                    options=options_with_none,
                    index=default_idx,
                    key=f"peer_col_{t}_{i}",
                )
            if chosen != "None":
                cols.append((t, cik, all_periods[chosen]))
            if review_target is None and fy_labels:
                review_target = (t, cik, comp_name, [all_periods[l] for l in fy_labels[:3]])

if not cols:
    st.info("Select at least one period (non-'None') to display financial statements.")
    st.stop()

def render_side_by_side(cols):
    st.subheader("Official SEC Filing Links")
    link_cols = st.columns(len(cols))
    for i, (t, cik, s) in enumerate(cols):
        with link_cols[i]:
            st.markdown(f"**{t}** · `{s['period']}` · [SEC Filing]({sec_link(cik, s['accn'])})")

    tables = build_comparison_table(cols)
    for title, df in tables.items():
        if title == "Cash Flow":
            st.markdown(
                "### Cash Flow "
                "<span style='font-size:0.55em; font-weight:normal; color:#9aa0a6;'>"
                "(Q columns show standalone 3-month quarter cash flow, not YTD cumulative)"
                "</span>",
                unsafe_allow_html=True,
            )
        else:
            st.markdown(f"### {title}")
        st.dataframe(df, use_container_width=True, height=(len(df) + 1) * 35 + 3)

def render_review_points(review_target):
    if review_target:
        t, cik, comp_name, ann = review_target
        st.subheader(f"Review Points — {t} ({comp_name})")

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
                for s in ann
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
                for s in ann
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
                for s in ann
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
                for s in ann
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
                for s in ann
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
                for s in ann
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
                for s in ann
            ]),
            hide_index=True,
            use_container_width=True,
        )

        # 8. Quick Ratio
        st.markdown("#### 8. Quick Ratio ((Cash + Accounts Receivable) / Current Liabilities)")
        st.caption("Measures instant debt-paying ability without selling inventory. Recommended: **≥ 1.0**.")
        st.dataframe(
            pd.DataFrame([
                {
                    "Source": s["end"][:7],
                    "Cash + AR": fmt_m(s["cash"] + s["ar"]),
                    "Current Liabilities": fmt_m(s["current_liabilities"]),
                    "Ratio": f"{s['quick_ratio']:.2f}",
                    "Check": badge(s["quick_ratio"], 1.0),
                }
                for s in ann
            ]),
            hide_index=True,
            use_container_width=True,
        )

        # 9. Times Interest Earned (Interest Coverage)
        st.markdown("#### 9. Times Interest Earned (Operating Income / Interest Expense)")
        st.caption("Measures how safely earnings cover interest payments. Recommended: **≥ 5x Pass**, **≥ 10x Excellent**.")
        st.dataframe(
            pd.DataFrame([
                {
                    "Source": s["end"][:7],
                    "Operating Income": fmt_m(s["operating_income"]),
                    "Interest Expense": fmt_m(abs(s["interest_expense"])),
                    "Coverage": f"{s['tie']:.1f} x" if s["tie"] is not None else "No Interest / N/A",
                    "Check": badge(s["tie"], 5.0, 10.0) if s["tie"] is not None else "🟢 Debt-Free / Low Int",
                }
                for s in ann
            ]),
            hide_index=True,
            use_container_width=True,
        )

        # 10. Liabilities-to-Equity Ratio
        st.markdown("#### 10. Liabilities-to-Equity Ratio (Total Liabilities / Stockholders' Equity)")
        st.caption("Lower means less reliance on debt. Compare against sector peers.")
        st.dataframe(
            pd.DataFrame([
                {
                    "Source": s["end"][:7],
                    "Total Liabilities": fmt_m(s["total_liabilities"] if s["total_liabilities"] else (s["total_assets"] - s["total_equity"])),
                    "Total Equity": fmt_m(s["total_equity"]),
                    "Ratio": f"{s['liab_to_eq']:.2f} x",
                }
                for s in ann
            ]),
            hide_index=True,
            use_container_width=True,
        )

        # 11. Return on Assets (ROA)
        st.markdown("#### 11. Return on Assets (ROA = Net Income / Total Assets)")
        st.caption("Measures profit generated from all assets without leverage distortion.")
        st.dataframe(
            pd.DataFrame([
                {
                    "Source": s["end"][:7],
                    "Net Income": fmt_m(s["net_income"]),
                    "Total Assets": fmt_m(s["total_assets"]),
                    "ROA": f"{s['roa']:.1f}%",
                }
                for s in ann
            ]),
            hide_index=True,
            use_container_width=True,
        )

if mode == "Single Company (Select up to 5 Periods)":
    tab1, tab2 = st.tabs(["Side-by-Side Statements", "Review Points (3Y)"])
    with tab1:
        render_side_by_side(cols)
    with tab2:
        render_review_points(review_target)
else:
    render_side_by_side(cols)

st.divider()
st.caption("Educational research tool only — not financial advice. Data fetched from official SEC EDGAR filings.")
