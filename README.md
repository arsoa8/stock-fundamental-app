# US Stock Fundamental Research

A Streamlit web app that pulls official SEC EDGAR XBRL filings (`data.sec.gov`) to compare US stocks side by side.

## Features
- **Single Company Mode:** Compare 1 company across up to 5 selectable 10-K (`FY`) or 10-Q (`Q`) filings (with a `None` option to hide columns), plus a dedicated **Review Points (3Y)** tab for the 3 most recent annual filings.
- **Same-Sector Peer Comparison Mode:** Compare up to 5 US tickers side by side (e.g., `NVDA`, `AMD`, `MU`, `XOM`, `CVX`, `LEN`, `DHI`, `TOL`) on any exact fiscal year or quarter.
- **Accurate Quarterly & Fiscal Labeling:**
  - Automatically converts cumulative `10-Q` YTD cash flows and D&A into standalone 3-month quarterly figures.
  - Clearly labels fiscal years and quarters alongside period-end dates (e.g., `FY2027 Q3 (2026-10)`).
  - Dollar-first formatting on the Income Statement (e.g., `$29,168m (25.2%)`) with full-height tables (no internal scrolling).
- **Side-by-Side Statements:**
  - Income Statement (Revenue, COGS, Gross Profit, SG&A, R&D, Operating Income, EBITDA, Interest Expense, Income Tax, D&A, Net Income)
  - Cash Flow (Operating, Investing, Financing, Stock Issued, Buybacks, Dividends, Ending Cash, Free Cash Flow, Payout Ratio)
  - Cash Conversion Cycle (`DIO`, `DSO`, `DPO`, `CCC`)
  - 3-Factor DuPont Framework (`Profitability × Efficiency × Leverage = ROE`)
- **Review Points (3Y) — 11 Financial Health Checks:**
  1. Current Ratio
  2. Retained Earnings / Total Equity
  3. Equity Ratio
  4. Operating Cashflow Margin
  5. Share Buybacks & Dividends
  6. MB-10: Gross Profit Margin
  7. MB-13: R&D Expense / Operating Income
  8. Quick Ratio
  9. Times Interest Earned (Interest Coverage)
  10. Liabilities-to-Equity Ratio
  11. Return on Assets (ROA)

## Disclaimer
Educational research tool only — not financial advice. Data is fetched from official SEC EDGAR filings.
