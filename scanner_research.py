"""Scanner-only price structure, evidence-weighted ranking and risk gates."""
from math import floor, isfinite

import pandas as pd

DECISIONS = ("STRONG BUY", "BUY", "WAIT FOR PULLBACK", "WAIT FOR BREAKOUT", "WATCHLIST", "AVOID", "NO TRADE")
WEIGHTS = {"technical": 35, "fundamental": 30, "volume": 15, "news": 10, "market_sector": 10}
QUESTIONS = {
    "prior_decline": "What evidence explains the prior price decline? Distinguish observed price action from known causes.",
    "cause_improvement": "Has the cause of the decline improved or disappeared?",
    "business_quality": "Is the business financially sound, recovering, or deteriorating?",
    "accumulation": "Does price and volume suggest accumulation? Do not infer investor identity from OHLCV.",
    "selling_pressure": "Is selling pressure declining?",
    "sector_strength": "Is the stock beating its sector over aligned dates?",
    "structure_change": "Has bearish price structure changed?",
    "volume_confirmation": "Does trading volume confirm the change?",
    "valuation": "Is valuation credible relative to the available peers or historical evidence?",
    "negative_events": "What negative events or material unresolved issues could invalidate the trade?",
    "entry_timing": "Is this an attractive entry, or should the trade wait?",
    "invalidation": "What specific evidence would disprove the thesis?",
}


def ratio_change(current, previous):
    return round(100 * (current / previous - 1), 3) if previous is not None and previous > 0 else None


def price_structure(bars, number):
    last = bars.iloc[-1]
    history = bars.tail(120)
    recent = history.tail(60)
    low, high = history.low, history.high

    def swings(values, maximum=False):
        neighbors = pd.concat([values.shift(i) for i in (-2, -1, 1, 2)], axis=1)
        edge = neighbors.max(axis=1) if maximum else neighbors.min(axis=1)
        return history[(values > edge if maximum else values < edge) & neighbors.notna().all(axis=1)]

    lows, highs = swings(low), swings(high, True)
    pivots = lows.tail(3)
    close = float(last.close)
    atr = number(last.atr)
    swing_low = float(lows.low.iloc[-1]) if not lows.empty else None
    higher_low = len(lows) >= 2 and lows.low.iloc[-1] > lows.low.iloc[-2]
    higher_high = len(highs) >= 2 and highs.high.iloc[-1] > highs.high.iloc[-2]
    trough_index = recent.low.tail(30).idxmin()
    earlier = recent.loc[recent.date < recent.loc[trough_index,"date"]]
    peak = float(earlier.high.max()) if len(earlier) >= 10 else None
    trough = float(recent.loc[trough_index,"low"])
    decline = ratio_change(trough, peak)
    prior_downtrend = decline is not None and decline <= -8 and len(recent) >= 30 and bool(
        recent.close.iloc[-15] < recent.close.iloc[-30] or recent.ema20.iloc[-12] < recent.ema20.iloc[-25])
    overhead = sorted({float(x) for x in highs.high if x > close})
    # Swing highs must precede the newest swing low so the same move cannot create its own trigger.
    earlier_highs = highs[highs.date < lows.date.iloc[-1]] if not lows.empty else highs.iloc[0:0]
    trigger = float(earlier_highs.high.iloc[-1]) if not earlier_highs.empty else number(last.resistance)
    closes = recent.close
    broken = trigger is not None and close > trigger and bool((closes.tail(15).shift() <= trigger).any())
    retest = broken and atr is not None and len(recent) >= 5 and any(
        recent.low.iloc[i] <= trigger + .35 * atr and recent.close.iloc[i] > trigger
        and (recent.close.iloc[:i] > trigger).tail(8).any() for i in range(len(recent)-5, len(recent)))
    support = swing_low
    reject = atr is not None and support is not None and last.low <= support + .65 * atr and close > last.open and close > support
    volume_ratio = number(last.volume / last.volume_average) if last.volume_average > 0 else None
    up = recent.close.diff()
    up_volume = float(recent.volume.where(up > 0, 0).tail(20).sum())
    down_volume = float(recent.volume.where(up < 0, 0).tail(20).sum())
    selling = recent.volume.where(up < 0, 0)
    selling_eases = bool(selling.tail(10).sum() < selling.iloc[-20:-10].sum()) if len(recent) >= 21 else None
    hidden = regular = None
    if len(lows) >= 2:
        a, b = lows.iloc[-2], lows.iloc[-1]
        if all(pd.notna(x) for x in (a.rsi, b.rsi)):
            hidden = bool(b.low > a.low and b.rsi < a.rsi)
            regular = bool(b.low < a.low and b.rsi > a.rsi and b.macd > a.macd)
    up_move, down_move = bars.high.diff(), -bars.low.diff()
    plus = up_move.where((up_move > down_move) & (up_move > 0), 0).ewm(alpha=1/14, adjust=False).mean()
    minus = down_move.where((down_move > up_move) & (down_move > 0), 0).ewm(alpha=1/14, adjust=False).mean()
    patterns = {}
    if atr is not None and len(pivots) >= 2:
        a, b = pivots.iloc[-2], pivots.iloc[-1]
        between = history[(history.date > a.date) & (history.date < b.date)]
        neckline = float(between.high.max()) if not between.empty else None
        patterns["double_bottom"] = bool(neckline and abs(a.low-b.low) <= atr and neckline - min(a.low,b.low) >= 1.5 * atr and close > neckline)
        if len(pivots) == 3:
            a, head, b = [row for _,row in pivots.iterrows()]
            neck = history[(history.date > a.date) & (history.date < b.date)].high.max()
            patterns["inverse_head_and_shoulders"] = bool(head.low < min(a.low,b.low)-.5*atr and abs(a.low-b.low) <= atr and close > neck)
    if len(recent) >= 22:
        left, middle, right = [recent.close.iloc[i:i+7].mean() for i in (-21, -14, -7)]
        patterns["rounded_bottom"] = bool(middle < min(left,right) and close > recent.high.iloc[-22:-15].max())
    if len(highs) >= 3 and len(lows) >= 3 and atr:
        h0,h1 = highs.high.iloc[-3], highs.high.iloc[-1]
        l0,l1 = lows.low.iloc[-3], lows.low.iloc[-1]
        patterns["falling_wedge_breakout"] = bool(h0 > h1 and l0 > l1 and 0 < h1-l1 < h0-l0 and close > h1)
    if len(history) >= 4:
        a,b,c = [history.iloc[i] for i in (-4,-3,-2)]
        body = abs(c.close-c.open)
        patterns["bullish_engulfing"] = bool(c.open <= b.close < b.open <= c.close and close > c.high)
        patterns["hammer"] = bool(body > 0 and min(c.open,c.close)-c.low >= 2*body and c.high-max(c.open,c.close) <= body and close > c.high)
        patterns["morning_star"] = bool(a.close < a.open and abs(b.close-b.open) < .5*(a.open-a.close)
                                        and c.close > (a.open+a.close)/2 and c.close > c.open and close > c.high)
    hist = bars.macd - bars.signal
    return {"from": str(bars.date.iloc[0].date()), "previous_close": float(bars.close.iloc[-2]) if len(bars)>1 else None,
            "prior_drawdown_pct": decline, "prior_downtrend": prior_downtrend, "bottom_stabilising": bool(higher_low or reject),
            "higher_low": bool(higher_low), "higher_high": bool(higher_high), "structure_break": bool(broken),
            "retest_confirmed": bool(retest), "support_rejection": bool(reject), "swing_support": support,
            "breakout_level": trigger, "overhead_levels": overhead[:8], "prior_highs": sorted({float(x) for x in highs.high}),
            "bullish_divergence": regular, "hidden_bullish_divergence": hidden, "macd_histogram": number(hist.iloc[-1]),
            "histogram_improving": bool(len(hist)>1 and hist.iloc[-1] > hist.iloc[-2]),
            "selling_pressure_easing": selling_eases, "up_down_volume_ratio": round(up_volume/down_volume, 3) if down_volume else None,
            "plus_di": number(100*plus.iloc[-1]/atr) if atr else None, "minus_di": number(100*minus.iloc[-1]/atr) if atr else None,
            "volume_breakout": bool(broken and (volume_ratio or 0)>=1.25), "patterns_confirmed": [k for k,v in patterns.items() if v],
            "turnover_median_20": number((bars.close*bars.volume).tail(20).median()),
            "relative_closes": {str(row.date.date()): float(row.close) for row in bars.tail(32).itertuples()}}


def stage(daily, weekly):
    support = daily.get("swing_support")
    if support and daily["close"] < support:
        return "FAILED"
    if not daily.get("prior_downtrend"):
        return None
    if (daily.get("structure_break") and daily.get("higher_low") and daily.get("volume_breakout")
            and weekly.get("above_ema20") and (daily.get("higher_high") or daily.get("retest_confirmed"))):
        return "CONFIRMED"
    if daily.get("bottom_stabilising") and (daily.get("structure_break") or daily.get("above_ema20")):
        return "DEVELOPING"
    if daily.get("bottom_stabilising") or daily.get("bullish_divergence"):
        return "EARLY WARNING"
    return None


def relative_strength(stock, benchmark):
    common = sorted(stock.keys() & benchmark.keys())[-21:]
    if len(common) < 21:
        return None
    first, last = common[0], common[-1]
    stock_change = ratio_change(stock[last], stock[first])
    bench_change = ratio_change(benchmark[last], benchmark[first])
    return round(stock_change - bench_change, 3) if stock_change is not None and bench_change is not None else None


def quality(checks, market):
    t = checks["technical"]["evidence"]
    d,w = t.get("daily", {}),t.get("weekly", {})
    f = checks["fundamental"]["evidence"]
    annual,quarter,ratios = (f.get(k, {}) for k in ("annual","quarterly","ratios"))
    cash, balance, sector = (f.get(k, {}) for k in ("cash_flow","balance_sheet","sector_metrics"))
    governance = f.get("governance", {})
    category = checks["fundamental"].get("sector_kind")
    positive = lambda x: isinstance(x, (float,int)) and isfinite(x) and x > 0
    operating = [positive(cash.get("operating_cash_flow")), positive(cash.get("free_cash_flow")),
                 positive(balance.get("interest_coverage")) and balance["interest_coverage"] >= 2]
    if category in {"bank","nbfc","insurance"}:
        operating = [sector.get("capital_position_acceptable") is True, sector.get("asset_quality_acceptable") is True,
                     sector.get("profitability_acceptable") is True]
    tech = 5*sum(bool(x) for x in (d.get("prior_downtrend"),d.get("higher_low"),d.get("higher_high"),d.get("structure_break"),
                                  d.get("retest_confirmed"),w.get("above_ema20"),d.get("patterns_confirmed") or d.get("bullish_divergence")))
    volume = 5*sum(((d.get("volume_ratio") or 0)>=1.25, (d.get("up_down_volume_ratio") or 0)>1.15,
                    d.get("selling_pressure_easing") is True and d.get("above_ema20") is True))
    fundamental = 3*sum((positive(annual.get("profit")), positive(quarter.get("profit")),positive(annual.get("revenue_cagr_pct")),
                         positive(quarter.get("revenue_yoy_pct")),positive(ratios.get("roe")), governance.get("critical_open") is False,
                         positive(ratios.get("p/e")) and positive(ratios.get("sector_p/e")) and ratios["p/e"] <= ratios["sector_p/e"], *operating))
    catalyst = checks.get("ai", {}).get("evidence", {}).get("event_assessments", [])
    news = min(10, 5 * sum(event.get("impact") == "positive" and event.get("confirmed") is True for event in catalyst))
    benchmark = 5*sum((positive(market.get("nifty_relative_pp")),positive(market.get("sector_relative_pp"))))
    scores = dict(zip(WEIGHTS,(tech,fundamental,volume,news,benchmark)))
    return scores | {"total":sum(scores.values())}


def decide(report, settings):
    checks = report["checks"]
    ai = checks["ai"]["evidence"]
    d = checks["technical"]["evidence"].get("daily", {})
    w = checks["technical"]["evidence"].get("weekly", {})
    f = checks["fundamental"]["evidence"]
    events = ai.get("event_assessments", [])
    phase = stage(d,w)
    proposed = ai.get("decision", "NO TRADE")
    decision = {"stage":phase, "decision":"NO TRADE", "qualified":False, "plan":None,
                "reason":"Required source evidence or AI assessment is incomplete."}
    if (f.get("governance", {}).get("critical_open") is True or phase == "FAILED"
            or any(e.get("critical") and e.get("confirmed") for e in events) or proposed == "AVOID"):
        return decision | {"decision":"AVOID","reason":"Verified material risk, invalidated structure, or AI rejection."}
    if (not report["fully_verified"] or not phase or proposed == "NO TRADE"
            or ai.get("business_health") not in {"healthy","recovering"}
            or (d.get("turnover_median_20") or 0)<settings.min_turnover
            or (d.get("close") or 0)<settings.min_price):
        return decision
    metrics = f.get("sector_metrics", {})
    finance = checks["fundamental"].get("sector_kind") in {"bank","nbfc","insurance"}
    annual, quarterly = f.get("annual", {}), f.get("quarterly", {})
    company_improving = (quarterly.get("net_margin_pct") is not None and quarterly.get("net_margin_prior_pct") is not None
                         and quarterly["net_margin_pct"] > quarterly["net_margin_prior_pct"]
                         and (quarterly.get("revenue_yoy_pct") or 0) > 0)
    if finance and not all(metrics.get(key) is True for key in
                           ("capital_position_acceptable","asset_quality_acceptable","profitability_acceptable")):
        return decision | {"decision":"AVOID","reason":"Required sector capital, asset quality or profitability tests did not pass."}
    if not ((annual.get("profit") or 0) > 0 and (quarterly.get("profit") or 0) > 0) and not (
            ai["business_health"] == "recovering" and company_improving):
        return decision | {"reason":"Reported profitability does not independently support the AI business assessment."}
    if proposed == "WATCHLIST":
        return decision | {"decision":proposed,"qualified":True,"reason":"Watch for further price confirmation."}
    if not all(d.get(k) for k in ("atr", "swing_support", "breakout_level")):
        return decision | {"reason":"No support, breakout level or ATR for a defensible trade plan."}
    quote = report["quote"]
    ltp = quote.get("ltp")
    if not ltp or (proposed in {"BUY","STRONG BUY"} and not quote.get("usable_for_entry")):
        return decision | {"reason":"A fresh or verified closing quote is required for this entry."}
    atr, trigger = d["atr"],d["breakout_level"]
    stop = floor((d["swing_support"]-.25*atr)*100)/100
    if phase != "CONFIRMED":
        proposed = "WAIT FOR BREAKOUT"
    elif proposed in {"BUY","STRONG BUY"} and (ltp>trigger+atr or ltp<trigger):
        proposed = "WAIT FOR PULLBACK" if ltp>trigger else "WAIT FOR BREAKOUT"
    entry_floor = trigger if proposed.startswith("WAIT") else ltp
    entry_ceiling = round(entry_floor + (.25*atr if proposed.startswith("WAIT") else 0), 2)
    entry_floor = round(entry_floor, 2)
    round_trip = entry_ceiling * settings.cost_bps / 10000
    per_share = entry_ceiling-stop+round_trip
    levels = [v for v in d.get("prior_highs",[]) if v > entry_ceiling + round_trip]
    if not 0<stop<entry_floor or len(levels)<2:
        return decision | {"reason":"No structurally valid stop or two observed overhead targets."}
    rr = (levels[0]-entry_ceiling-round_trip)/per_share
    if rr < 2:
        return decision | {"reason":"First observed target provides less than 2:1 after estimated costs."}
    risk = settings.capital*settings.risk_percent/100
    capital_per_share = entry_ceiling+round_trip
    qty = min(floor(risk/per_share),floor(settings.capital/capital_per_share))
    if not qty:
        return decision | {"reason":"Configured capital and risk do not support a whole share."}
    return decision | {"decision":proposed,"qualified":True,"reason":"Evidence and trade-risk checks passed.",
        "plan":{"entry_low":entry_floor,"entry_high":entry_ceiling,"breakout":trigger,"stop":stop,"target1":levels[0],
                "target2":levels[1],"reward_risk":round(rr,2),"holding_sessions":"5–15","max_risk":round(risk,2),
                "planned_risk":round(qty*per_share,2),"quantity":qty,"estimated_round_trip_bps":settings.cost_bps,
                "invalidation":"Exit if the stop trades. Do not enter if price closes below the breakout level before entry. An execution gap can exceed planned risk.",
                "trailing":"After target 1 trades, trail below the newest confirmed higher low. Never widen the stop."}}
