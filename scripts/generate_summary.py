#!/usr/bin/env python3
"""
AI Market Summary Generator
Reads scanner_data.json, sends key data to OpenAI, and writes an AI-generated
market summary back into scanner_data.json for the website.

Usage: python3 scripts/generate_summary.py [--force]
  - Requires OPENAI_API_KEY environment variable
  - Use --force to regenerate even if summary already exists for today
  - Reads data/scanner_data.json (must exist)
  - Adds "ai_summary" key to scanner_data.json
"""

import json
import os
import sys
import urllib.request
import urllib.error
from datetime import datetime, timezone

if __package__:
    from .market_sessions import equity_fetch_session
    from .scanner_summary import summary_matches_snapshot
else:
    from market_sessions import equity_fetch_session
    from scanner_summary import summary_matches_snapshot

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(SCRIPT_DIR)
DATA_FILE = os.path.join(PROJECT_DIR, "data", "scanner_data.json")

MODEL = os.environ.get("OPENAI_MODEL", "gpt-5.2")
MAX_COMPLETION_TOKENS = 5000

SYSTEM_PROMPT = """You are a senior market analyst writing a concise daily EMA scanner briefing.
You analyze weekly EMA trend data (8W, 13W, 21W) across the top 300 US stocks by market cap.

Your audience is an active swing trader who uses weekly EMA structure to find entries.
They especially value:
- Bear Rally stocks that also have bullish crossover alerts (early reversal signals)
- Pullback entry opportunities in established uptrends
- Volume context on pullbacks: low relative volume (<0.8x avg) = orderly selling, higher quality entry;
  high relative volume (>1.5x avg) = potential institutional selling, use caution
- Sector rotation themes and momentum acceleration
- Risk warnings about deteriorating trends

You will also receive EMA positioning data for SPY (S&P 500), QQQ (Nasdaq 100), and BTC (Bitcoin) as market context.
Use their EMA structure to inform your overall market bias. For example:
- Both Full Bull = strong broad market uptrend, pullbacks are higher conviction
- SPY Full Bull but QQQ in pullback = tech rotation out
- Both in bear structure = defensive market environment
- BTC Full Bull with SPY Full Bull = max risk-on environment
- BTC in bear structure while SPY bull = divergence, watch for correlation snap

You may also receive today's market news headlines. Use them to explain what drove price action
and connect the news narrative to the EMA/technical data. Be skeptical of hype — focus on
news that actually moved stocks or sectors in a meaningful way.

Be direct, use trader language, and focus on actionable observations.
Concise bullet points preferred over long paragraphs.
Only mention common stocks — skip preferred shares (tickers with / or . in them)."""

SCHEMA = {
    "market_overview": {
        "bias": "one of: bullish, bearish, neutral, mixed",
        "bias_label": "human-readable like 'Leaning Bullish', 'Cautiously Bearish'",
        "headline": "1 sentence market summary",
        "detail": "1-2 sentences with key stats backing the headline",
        "index_signals": {
            "SPY": "signal string e.g. Full Bull",
            "QQQ": "signal string e.g. Bull Pullback \u2192 13W",
            "BTC": "signal string e.g. Full Bear"
        }
    },
    "reversal_candidates": {
        "headline": "section title for bear rally + crossover setups",
        "items": [
            {
                "symbol": "TICKER",
                "name": "Company Name",
                "signal": "exact signal string from data",
                "crossover_detail": "crossover alert text if applicable, or null",
                "note": "1 sentence on why this is interesting",
                "type": "bull"
            }
        ]
    },
    "pullback_setups": {
        "headline": "section title for pullback entries",
        "items": [
            {
                "symbol": "TICKER",
                "name": "Company Name",
                "signal": "exact signal string from data",
                "price_vs_21w": 0.0,
                "vol_quality": "Low Vol or Normal Vol or High Vol or Vol unavailable",
                "note": "1 sentence on the setup quality — mention volume context",
                "type": "bull"
            }
        ]
    },
    "momentum_themes": {
        "headline": "section title for momentum",
        "detail": "1-2 sentences on which themes/sectors are showing accelerating momentum",
        "top_names": ["TICKER1", "TICKER2", "TICKER3"]
    },
    "sector_analysis": {
        "headline": "section title",
        "strongest": [
            {"sector": "Name", "net_score": 0.0, "bull_pct": 0.0, "note": "1 sentence"}
        ],
        "weakest": [
            {"sector": "Name", "net_score": 0.0, "bear_pct": 0.0, "note": "1 sentence"}
        ],
        "detail": "1-2 sentences on sector rotation narrative"
    },
    "risk_warnings": {
        "headline": "section title",
        "items": [
            {"text": "concise risk warning", "type": "caution or bear"}
        ]
    },
    "news_drivers": {
        "headline": "What Moved Markets",
        "summary": "2-3 sentence overview of the key news themes driving today's action",
        "items": [
            {"text": "concise news driver bullet point"}
        ]
    }
}


def fetch_market_news(max_headlines=15):
    """Fetch today's market news from Finnhub. Returns list of headline dicts."""
    api_key = os.environ.get("FINNHUB_KEY", "")
    if not api_key:
        print("  FINNHUB_KEY not set — skipping news fetch.")
        return []

    url = f"https://finnhub.io/api/v1/news?category=general&token={api_key}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "DaveyBitcoins/1.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            articles = json.loads(resp.read().decode())

        # Finnhub returns newest first; take top N
        headlines = []
        for a in articles[:max_headlines]:
            headlines.append({
                "headline": a.get("headline", ""),
                "source": a.get("source", ""),
                "summary": a.get("summary", "")[:200],  # trim long summaries
                "url": a.get("url", ""),
            })
        print(f"  Fetched {len(headlines)} market news headlines from Finnhub.")
        return headlines

    except (urllib.error.URLError, json.JSONDecodeError, KeyError) as e:
        print(f"  Warning: News fetch failed: {e}")
        return []


def extract_prompt_data(data):
    """Extract focused data for the OpenAI prompt."""
    dashboard = data["dashboard"]

    # Top pullback setups (first 10)
    pullbacks_top = [{
        "symbol": s["symbol"], "name": s["name"], "signal": s["signal"],
        "price_vs_21w": s["price_vs_21w"], "price_vs_13w": s["price_vs_13w"],
        "price_vs_8w": s["price_vs_8w"], "mkt_cap_b": s["mkt_cap_b"],
        "sector": s["sector"], "analyst": s.get("analyst", ""),
        "rel_vol": s.get("rel_vol", 0), "vol_quality": s.get("vol_quality", "Normal Vol")
    } for s in data["pullbacks"][:10]]

    # Top 8 momentum leaders
    momentum_top = [{
        "symbol": s["symbol"], "name": s["name"],
        "spread_score": s["spread_score"], "price_vs_21w": s["price_vs_21w"],
        "sector": s["sector"]
    } for s in data["momentum_leaders"][:8]]

    # Sector heatmap (all sectors)
    sectors = data["sector_heatmap"]

    # Bearish stocks: Bear Rally + Full Bear + Bearish (unstacked)
    bearish_signals = {"Bear Rally above 13W", "Bear Rally \u2192 13W", "Full Bear", "Bearish (unstacked)"}
    bear_rallies = [{
        "symbol": s["symbol"], "name": s["name"], "signal": s["signal"],
        "price_vs_8w": s["price_vs_8w"], "price_vs_13w": s["price_vs_13w"],
        "price_vs_21w": s["price_vs_21w"], "sector": s["sector"],
        "mkt_cap_b": s["mkt_cap_b"], "analyst": s.get("analyst", "")
    } for s in data["full_scanner"] if s["signal"] in bearish_signals]

    # Crossover alerts with bullish potential
    bullish_crossovers = [{
        "symbol": s["symbol"], "name": s["name"], "signal": s["signal"],
        "alert": s["alert"], "mkt_cap_b": s["mkt_cap_b"],
        "sector": s["sector"], "analyst": s.get("analyst", "")
    } for s in data["crossover_alerts"] if "bullish cross" in s.get("alert", "")]

    # Cross-reference: bearish stocks that also have bullish crossover alerts
    # Include the alert text so the AI can copy it verbatim
    crossover_by_symbol = {s["symbol"]: s["alert"] for s in bullish_crossovers}
    bear_rally_with_crossover = [{**s, "crossover_alert": crossover_by_symbol[s["symbol"]]}
                                  for s in bear_rallies if s["symbol"] in crossover_by_symbol]

    # Bull Breakdowns
    breakdowns = [s for s in data["full_scanner"] if s["signal"] == "Bull Breakdown"]

    # Worst bears (deepest below 21W)
    worst_bears = [{
        "symbol": s["symbol"], "name": s["name"],
        "price_vs_21w": s["price_vs_21w"], "sector": s["sector"],
        "mkt_cap_b": s["mkt_cap_b"]
    } for s in data["bear_list"][:5]]

    return {
        "date": data["meta"]["date"],
        "total_stocks": data["meta"]["total_stocks"],
        "index_context": data.get("index_context", []),
        "dashboard": dashboard,
        "pullbacks_top": pullbacks_top,
        "momentum_top": momentum_top,
        "sectors": sectors,
        "bear_rallies": bear_rallies,
        "bullish_crossovers": bullish_crossovers[:15],  # trim for token budget
        "bear_rally_with_crossover": bear_rally_with_crossover,
        "bull_breakdowns_count": len(breakdowns),
        "worst_bears": worst_bears,
    }


def build_user_prompt(d):
    """Construct the user prompt with scanner data."""
    index_section = ""
    if d.get("index_context"):
        index_section = f"""
## Market Index Context (SPY, QQQ & BTC)
{json.dumps(d['index_context'], indent=2)}
These represent the broad market (S&P 500), tech-heavy (Nasdaq 100), and crypto (Bitcoin) trend context.
Factor their EMA positioning into your overall market bias assessment.
Include their exact signal strings in market_overview.index_signals.
"""

    news_section = ""
    if d.get("news_headlines"):
        news_section = f"""
## Today's Market News Headlines
{json.dumps(d['news_headlines'], indent=2)}
Use these headlines to write a concise "news_drivers" section explaining what drove market action today.
Connect the news to the EMA/price action data where relevant.
"""

    return f"""Analyze this EMA scanner data for {d['date']} and return a JSON summary.
{index_section}
{news_section}
## Signal Distribution
{json.dumps(d['dashboard'], indent=2)}

## Top Pullback Setups
{json.dumps(d['pullbacks_top'], indent=2)}

## Top Momentum Leaders (by spread score)
{json.dumps(d['momentum_top'], indent=2)}

## Sector Heatmap
{json.dumps(d['sectors'], indent=2)}

## Bear Rally Stocks (bearish EMA structure, price rallying up)
{json.dumps(d['bear_rallies'], indent=2)}

## Bear Rallies WITH Bullish Crossover Alerts (REVERSAL CANDIDATES — highlight these)
{json.dumps(d['bear_rally_with_crossover'], indent=2)}

## Bullish Crossover Alerts (EMAs about to cross bullish)
{json.dumps(d['bullish_crossovers'], indent=2)}

## Additional Context
- Bull Breakdowns (uptrend cracking): {d['bull_breakdowns_count']}
- Deepest Bears: {json.dumps(d['worst_bears'], indent=2)}

Return ONLY valid JSON matching this exact structure (no markdown, no code fences):
{json.dumps(SCHEMA, indent=2)}

Rules:
- market_overview.index_signals: include the exact signal string for SPY, QQQ, and BTC from the index context data. If no index data provided, omit this field
- market_overview.bias must be one of: "bullish", "bearish", "neutral", "mixed"
- market_overview.bias_label: human-readable like "Leaning Bullish", "Cautiously Bearish", "Neutral / Mixed"
- reversal_candidates.items: ONLY pick from the "Bear Rallies WITH Bullish Crossover Alerts" section. Each item.crossover_detail MUST be copied VERBATIM from the crossover_alert field in that data — do NOT rephrase or invent crossover text. Max 5 items. If that section is empty, pick the most notable bearish stocks with bullish crossover alerts. Each item.type = "bull". Skip preferred shares (tickers with / or .)
- pullback_setups.items: Pick the 3-5 most interesting pullback setups (prioritize large-cap, well-known names). Each item.type = "bull". Each item.vol_quality must be copied from the data (Low Vol, Normal Vol, High Vol, or Vol unavailable). Mention volume context in the note (e.g. "Low volume pullback suggests orderly selling" or "High volume — watch for institutional distribution"). Skip preferred shares
- momentum_themes.top_names: 3-5 tickers showing strongest momentum. Skip preferred shares
- sector_analysis.strongest: Top 3 sectors by net_score. sector_analysis.weakest: Bottom 3 sectors
- risk_warnings.items: 2-4 concise warnings. item.type is "caution" or "bear"
- news_drivers: If news headlines were provided, write a 2-3 sentence summary and 3-5 bullet points connecting the day's news to market action. If no news data, set summary to "News data unavailable." and items to empty array
- All text fields should be concise (1-2 sentences max)
- Use ticker symbols in ALL CAPS
- signal field must use the exact signal string from the data (e.g. "Bear Rally above 13W", "Bull Pullback → 21W")
"""


def call_openai(system_prompt, user_prompt):
    """Call OpenAI Chat Completions API and return parsed JSON."""
    api_key = os.environ["OPENAI_API_KEY"]
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "response_format": {"type": "json_object"},
        "max_completion_tokens": MAX_COMPLETION_TOKENS,
        "reasoning_effort": "low",
    }

    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "DaveyBitcoins/1.0",
        },
        method="POST",
    )

    with urllib.request.urlopen(req, timeout=120) as resp:
        response = json.loads(resp.read().decode("utf-8"))

    raw_text = response["choices"][0]["message"]["content"].strip()

    # Strip any accidental markdown code fences
    if raw_text.startswith("```"):
        raw_text = raw_text.split("\n", 1)[1]
    if raw_text.endswith("```"):
        raw_text = raw_text.rsplit("```", 1)[0]
    raw_text = raw_text.strip()

    return json.loads(raw_text)


def validate_summary(summary):
    """Basic validation of the AI response structure."""
    required_keys = [
        "market_overview", "reversal_candidates",
        "pullback_setups", "momentum_themes",
        "sector_analysis", "risk_warnings"
    ]
    for key in required_keys:
        if key not in summary:
            raise ValueError(f"Missing required key: {key}")

    # Validate market_overview
    mo = summary["market_overview"]
    if mo.get("bias") not in ("bullish", "bearish", "neutral", "mixed"):
        raise ValueError(f"Invalid bias value: {mo.get('bias')}")
    for field in ("bias_label", "headline", "detail"):
        if not mo.get(field):
            raise ValueError(f"Missing market_overview.{field}")

    # Validate items arrays exist
    if not isinstance(summary["reversal_candidates"].get("items"), list):
        raise ValueError("reversal_candidates.items must be a list")
    if not isinstance(summary["pullback_setups"].get("items"), list):
        raise ValueError("pullback_setups.items must be a list")
    if not isinstance(summary["risk_warnings"].get("items"), list):
        raise ValueError("risk_warnings.items must be a list")


def main():
    force = "--force" in sys.argv

    # Load existing scanner data
    if not os.path.exists(DATA_FILE):
        print(f"Warning: {DATA_FILE} not found. Skipping AI summary generation.")
        return 0

    with open(DATA_FILE, "r") as f:
        data = json.load(f)

    # Clean up stale/undated briefings even if generation cannot run today.
    existing = data.get("ai_summary")
    if existing is not None and not summary_matches_snapshot(existing, data["meta"]):
        data.pop("ai_summary", None)
        with open(DATA_FILE, "w") as f:
            json.dump(data, f, indent=2)
        existing = None

    if not os.environ.get("OPENAI_API_KEY"):
        print("Warning: OPENAI_API_KEY not set. Skipping AI summary generation.")
        return 0

    # --force does not turn a BTC-only refresh into a new equity briefing.
    if data["meta"]["date"] != equity_fetch_session():
        print("No newly closed equity session today. Keeping the existing AI summary.")
        return 0

    if not force and summary_matches_snapshot(existing, data["meta"]):
        print(f"AI summary already matches the {data['meta']['date']} snapshot. Skipping. (use --force to override)")
        return 0

    try:
        # Fetch market news headlines
        news_headlines = fetch_market_news()

        prompt_data = extract_prompt_data(data)
        prompt_data["news_headlines"] = news_headlines
        user_prompt = build_user_prompt(prompt_data)

        print("Generating AI market summary...")
        summary = call_openai(SYSTEM_PROMPT, user_prompt)

        # Validate structure
        validate_summary(summary)

        # Add metadata
        summary["generated_at"] = datetime.now(timezone.utc).isoformat()
        summary["source_date"] = data["meta"]["date"]
        summary["source_generated_at"] = data["meta"]["generated_at"]
        summary["model"] = MODEL
        summary["provider"] = "openai"
        summary["generated_by"] = "Codex"

        # Write back to scanner_data.json
        data["ai_summary"] = summary
        with open(DATA_FILE, "w") as f:
            json.dump(data, f, indent=2)

        print(f"AI summary written to {DATA_FILE}")
        print(f"  Bias: {summary['market_overview']['bias_label']}")
        print(f"  Reversal candidates: {len(summary['reversal_candidates']['items'])}")
        print(f"  Pullback setups: {len(summary['pullback_setups']['items'])}")
        print(f"  Risk warnings: {len(summary['risk_warnings']['items'])}")

    except Exception as e:
        print(f"Warning: AI summary generation failed: {e}")
        print("Pipeline continuing without AI summary.")
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
