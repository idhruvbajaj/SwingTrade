"""Completed-session screening rules for NSE cash equities."""

PRESETS = {
    "breakout": "Volume-backed breakout",
    "pivot": "Near pivot",
    "vcp": "Volatility contraction",
    "darvas": "Darvas Box breakout",
    "pullback": "Pullback and retest",
    "stage2": "Stage 2 uptrend",
    "relative": "Relative-strength leader",
    "failed": "Failed breakout",
}

# Official NSE Indices constituent files verified for these benchmarks.
SECTOR_FILES = {
    "Banking": "niftybank", "PSU Banks": "niftypsubank", "Pharmaceuticals": "niftypharma",
    "Healthcare": "niftyhealthcare", "IT": "niftyit", "Auto": "niftyauto",
    "Infrastructure": "niftyinfra", "Energy": "niftyenergy", "Metals": "niftymetal",
    "FMCG": "niftyfmcg", "Realty": "niftyrealty", "Consumer Durables": "niftyconsumerdurables",
}


def inspect(candles, benchmark):
    """Require a matched current session and sufficient indicator history."""
    if len(candles) < 220 or len(benchmark) < 22:
        return None
    latest = candles.iloc[-1]
    if latest.date != benchmark.date.iloc[-1]:
        return None
    comparison = benchmark.tail(22).merge(candles, on="date", suffixes=("_index", ""))
    if len(comparison) != 22:
        return None

    close = float(latest.close)
    previous = candles.iloc[:-1]
    pivot = float(previous.high.tail(20).max())
    average_volume = float(previous.volume.tail(20).mean())
    volume_ratio = float(latest.volume) / average_volume if average_volume > 0 else None
    turnover = float((previous.close.tail(20) * previous.volume.tail(20)).median())
    excess = 100 * float(close / comparison.close.iloc[0]
                         - comparison.close_index.iloc[-1] / comparison.close_index.iloc[0])
    ema50 = candles.close.ewm(span=50, adjust=False).mean()
    ema200 = candles.close.ewm(span=200, adjust=False).mean()
    breakout = close > pivot and volume_ratio is not None and volume_ratio >= 1.5

    # Three prior 10-session ranges with progressively tighter price action.
    prior = previous.tail(30)
    ranges = [float((block.high.max() - block.low.min()) / block.close.iloc[-1])
              for block in (prior.iloc[:10], prior.iloc[10:20], prior.iloc[20:])]
    box = previous.tail(10)
    box_ceiling = float(box.high.max())
    prior_peak = float(previous.high.iloc[-70:-10].max())
    old_pivot = float(previous.high.iloc[-26:-6].max())
    previous_breakout = bool((previous.close.tail(6) > old_pivot).any())

    rules = {
        "breakout": (breakout, "Closing price exceeded the preceding 20-session high on at least 1.5× prior average volume."),
        "pivot": (0 < pivot / close - 1 <= .03 and close > ema50.iloc[-1], "Close is within 3% below the prior 20-session high and above EMA 50."),
        "vcp": (ranges[0] > ranges[1] > ranges[2] and ranges[2] <= .08 and close > ema50.iloc[-1], "Three consecutive 10-session ranges contracted and the latest range was 8% or less."),
        "darvas": (breakout and box_ceiling >= prior_peak and box.low.min() >= .9 * box_ceiling, "Price cleared a tight 10-session box formed at a prior high on confirmed breakout volume."),
        "pullback": (previous_breakout and .98 * old_pivot <= latest.low <= 1.02 * old_pivot and close >= old_pivot, "Price retested a recent breakout pivot and closed back at or above it."),
        "stage2": (close > ema50.iloc[-1] > ema200.iloc[-1] and ema200.iloc[-1] > ema200.iloc[-21], "Price is above EMA 50 and a rising EMA 200, with EMA 50 above EMA 200."),
        "relative": (excess >= 5 and close > ema50.iloc[-1], "Stock outperformed Nifty 50 by at least five percentage points over 21 aligned sessions."),
        "failed": (previous_breakout and close < old_pivot, "Close fell below a recently cleared resistance level."),
    }
    # Rule-based plan: stop at the 10-session low (risk held to 1-7%), target at least 2R or the prior high.
    stop = min(max(float(candles.low.tail(10).min()), close * .93), close * .99)
    target = max(float(previous.high.tail(250).max()), close + 2 * (close - stop))
    return {
        "stop": round(stop, 2), "target": round(target, 2),
        "close": close, "date": latest.date.date().isoformat(),
        "excess_pp": round(excess, 2), "volume_ratio": None if volume_ratio is None else round(volume_ratio, 2),
        "turnover": round(turnover), "matches": {name: reason for name, (matched, reason) in rules.items() if matched},
        "above_dma50": bool(close > candles.close.tail(50).mean()),
        "volume": float(latest.volume), "average_volume": average_volume,
    }
