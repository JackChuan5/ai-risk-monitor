# AI Build-out Risk Monitor

A self-updating stress index for the AI build-out. It tracks the whole chain: the hyperscalers that buy compute, the chip, neocloud and power companies that sell to them, and the credit markets that increasingly fund it. Every weekday after the US close, a GitHub Actions job pulls fresh market, credit and SEC filing data, rebuilds the index and redeploys the site to GitHub Pages.

**Live site:** `https://<your-username>.github.io/ai-risk-monitor/`

Built by Yuchi Zhang for EGRMGMT 534 (Duke, Fall 2026).

## What the index measures

| Component | Weight | Inputs |
|---|---|---|
| Hyperscalers (MSFT, GOOGL, AMZN, META, ORCL) | 20% | drawdown, 21d realised vol, 3m return vs SPY, breadth below 50d MA, avg pairwise correlation |
| Compute & Semis (NVDA, AMD, AVGO, TSM, MU) | 20% | same five market signals |
| Neocloud & Data Centers (CRWV, NBIS, EQIX, DLR) | 15% | same five market signals |
| Power & Grid (VST, CEG, GEV, VRT, ETN) | 10% | same five market signals |
| Funding & Credit (FRED) | 25% | IG OAS, HY OAS, HY–IG gap, Moody's Baa spread, 3m change in 10y real yield, VXN–VIX |
| Capex Strain (SEC XBRL) | 10% | hyperscaler TTM capex / operating cash flow, debt growth YoY |

Each raw signal is z-scored against its own trailing 3 years (no look-ahead), signed so + means stress, and clipped at ±3. Component score = 100·Φ(mean z). Composite = 100·Φ(weighted mean of component z's). 50 = average for the trailing three years. Regimes: Calm < 40, Normal 40–60, Elevated 60–75, Stress ≥ 75.

FRED only serves the ICE BofA spread series from late 2023, so the IG, HY and HY–IG signals start counting around December 2024 (each signal needs 252 observations). Before then, Moody's Baa spread (`BAA10Y`, full history on FRED) stands in as the credit-spread signal; it is switched off automatically once the ICE IG spread has a z-score, because its level tracks the ICE spreads only loosely. FRED values are used with a one-day lag (they are published the next morning), so the history never uses a number before it was public. Quarterly SEC data enters the index 45 days after quarter end, and a quarter only counts once all five companies have reported it.

The "Does it work?" section compares each day's reading with the AI basket's *next* 3-month volatility, max drawdown and return.

Everything that defines the index (tickers, signals, weights, windows) lives in [`pipeline/config.py`](pipeline/config.py).

## Deploy it (about 10 minutes)

1. **Create a public repo** on GitHub named `ai-risk-monitor` and push this folder to it:
   ```bash
   cd ai-risk-monitor
   git init && git add . && git commit -m "AI Build-out Risk Monitor"
   git branch -M main
   git remote add origin https://github.com/<your-username>/ai-risk-monitor.git
   git push -u origin main
   ```
2. **Turn on Pages:** repo → Settings → Pages → Build and deployment → Source: **GitHub Actions**.
3. **Add a FRED API key** (free, https://fred.stlouisfed.org/docs/api/api_key.html): Settings → Secrets and variables → Actions → *New repository secret*, name `FRED_API_KEY`. (Without it the pipeline falls back to FRED's public CSV endpoint, which works but is less reliable.)
4. **Set the SEC contact string** (the SEC asks automated clients to identify themselves): same page → *Variables* tab → *New repository variable*, name `SEC_USER_AGENT`, value like `Your Name your-email@example.com`.
5. **Run it:** Actions → *Update data and deploy* → *Run workflow*. The first run takes a few minutes (it downloads history back to 2019). When it is green, the site is live at the URL above and the "Demo data" banner is gone.

After that it runs by itself every weekday at 22:37 UTC. Each run commits the refreshed cache in `data/` (which also keeps the repo active, so GitHub does not pause the schedule).

### Check after the first live run

- **Capex table:** confirm each company's latest capex and operating cash flow roughly match its latest 10-Q. XBRL tags differ between companies; if one looks off, change the concept order in `SEC_CONCEPTS` in `config.py`.
- **Credit charts:** FRED may only serve the most recent few years of the ICE BofA spread series. The pipeline keeps everything it has downloaded in `data/fred.csv`, so the history only grows from there.
- **Sources line:** the hero shows how fresh each source is (prices, credit spreads, filings, options). If a fetch fails, the pipeline keeps the last good data and that line says so.
- **Options panel:** implied vols are inverted from quote mid-prices with Black-Scholes (Yahoo's own IV field is unreliable after hours). If a run happens while the market is closed, only last trades are available and the page flags that snapshot as noisier. Free sources have no historical option chains, so the pipeline records one snapshot per day in `data/options_history.csv`; the history builds up from the first run.

## Run locally

Python 3.12:

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m pipeline.build            # live data
python -m pipeline.build --offline  # synthetic demo data, no network
python -m http.server -d site 8000  # open http://localhost:8000
python -m pytest -q
```

## Layout

```
pipeline/
  config.py      universe, signals, weights, regimes
  fetch.py       Yahoo Finance prices + option chains, FRED, SEC EDGAR XBRL (with CSV cache fallback)
  index.py       signals -> rolling z-scores -> component scores -> composite
  backtest.py    forward-looking validation
  narrative.py   auto-written "today's read"
  build.py       entry point; writes site/data/*.json (each source falls back to its cache if it fails)
  mock.py        synthetic data for offline runs and tests
tests/              pytest: no look-ahead, TTM conversion (incl. June/May fiscal years), contributions,
                    offline build, and every fetcher against fake HTTP/yfinance responses
content/thesis.md   my written view (rendered into the page; edit freely)
site/               static site (index.html, style.css, app.js, vendored d3 + Observable Plot + fonts)
data/               cached raw data, updated by the workflow
.github/workflows/update.yml
```

Not investment advice.
