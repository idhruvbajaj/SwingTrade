"""Fixed long-only price rules and chronological validation."""
import math

import numpy as np
import pandas as pd


STRATEGIES = ("trend_pullback", "trend_following", "support_pullback", "breakout", "combined", "bullish_reversal")
NAMES = dict(zip(STRATEGIES, (
    "High Win-Rate Trend Pullback", "Trend Following", "Support-Based Pullback",
    "Breakout Trading", "Combined Strategy", "Bullish Reversal",
)))


def prepare(candles):
    frame = candles.copy()
    close = frame.close
    for window in (9, 20, 50, 200):
        frame[f"ema{window}"] = close.ewm(span=window, adjust=False, min_periods=window).mean()
    for window in (20, 50, 100, 200):
        frame[f"sma{window}"] = close.rolling(window).mean()
    delta = close.diff()
    gains = delta.clip(lower=0).ewm(alpha=1/14, adjust=False, min_periods=14).mean()
    losses = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False, min_periods=14).mean()
    frame["rsi"] = (100 * gains / (gains + losses)).where((gains + losses) > 0)
    frame["macd"] = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
    frame["signal"] = frame.macd.ewm(span=9, adjust=False).mean()
    true_range = pd.concat((frame.high - frame.low, (frame.high - close.shift()).abs(),
                            (frame.low - close.shift()).abs()), axis=1).max(axis=1)
    frame["atr"] = true_range.ewm(alpha=1/14, adjust=False).mean()
    up, down = frame.high.diff(), -frame.low.diff()
    positive = up.where((up > down) & (up > 0), 0).ewm(alpha=1/14, adjust=False).mean()
    negative = down.where((down > up) & (down > 0), 0).ewm(alpha=1/14, adjust=False).mean()
    dx = 100 * (positive - negative).abs() / (positive + negative).replace(0, np.nan)
    frame["adx"] = dx.ewm(alpha=1/14, adjust=False).mean()
    frame["volume_average"] = frame.volume.shift().rolling(20).mean()
    frame["support"] = frame.low.shift().rolling(20).min()
    frame["resistance"] = frame.high.shift().rolling(20).max()
    frame["week52_high"] = frame.high.rolling(252).max()
    frame["week52_low"] = frame.low.rolling(252).min()
    deviation = close.rolling(20).std()
    frame["bb_upper"], frame["bb_lower"] = frame.sma20 + 2 * deviation, frame.sma20 - 2 * deviation
    return frame


def bullish_reversal(frame):
    return ((frame.close.shift() <= frame.ema20.shift()) & (frame.close > frame.ema20)
            & (frame.close > frame.open) & (frame.close > frame.close.shift())
            & (frame.macd > frame.signal) & (frame.volume_average > 0)
            & (frame.volume >= 1.2 * frame.volume_average)
            & (frame.close > frame.sma50) & (frame.rsi > 50)).fillna(False)


def signal_mask(frame, strategy):
    if strategy == "bullish_reversal":
        return bullish_reversal(frame)
    trend = (frame.ema20 > frame.ema50) & (frame.ema50 > frame.ema200)
    momentum = frame.macd > frame.signal
    volume = (frame.volume_average > 0) & (frame.volume >= 1.2 * frame.volume_average)
    bullish = (frame.close > frame.open) & (frame.close > frame.close.shift())
    recovering = frame.rsi.shift().between(40, 55) & (frame.rsi > frame.rsi.shift())
    pullback = trend & ((frame.low - frame.ema20).abs() <= frame.atr) & recovering & momentum & bullish & volume
    support = ((frame.low - frame.support).abs() <= frame.atr * .5) & bullish & recovering & volume
    breakout = (frame.close > frame.resistance) & (frame.close.shift() <= frame.resistance) & volume
    following = trend & momentum & (frame.adx >= 25) & (frame.close > frame.ema20)
    masks = dict(zip(STRATEGIES, (pullback, following, support, breakout, trend & momentum & (pullback | support | breakout))))
    return masks[strategy].fillna(False)


def metrics(pnls, equity, capital):
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    peak, drawdown = capital, 0
    for value in equity:
        peak = max(value, peak)
        drawdown = max(drawdown, 100 * (peak - value) / peak)
    return {
        "trades": len(pnls), "winning_trades": len(wins), "losing_trades": len(losses),
        "win_rate": len(wins) * 100 / len(pnls) if pnls else None,
        "average_win": sum(wins) / len(wins) if wins else None,
        "average_loss": sum(losses) / len(losses) if losses else None,
        "expectancy": sum(pnls) / len(pnls) if pnls else None,
        "profit_factor": sum(wins) / -sum(losses) if losses else ("∞" if wins else None),
        "max_drawdown_pct": drawdown, "return_pct": 100 * sum(pnls) / capital,
    }


def simulate(frame, signals, start, end, capital, max_loss, cost_bps):
    cost = cost_bps / 10000
    cash, position, pnls, equity = capital, None, [], []
    bars = list(frame.itertuples(index=False))
    for index in range(start, end):
        bar = bars[index]
        if position is None and index > start and signals.iloc[index - 1] and bar.open > 0:
            entry = bar.open
            risk = 2 * bars[index - 1].atr
            if risk > 0 and entry > risk:
                stop = entry - risk
                per_share = entry * (1 + cost) - stop * (1 - cost)
                target = (entry * (1 + cost) + 2 * per_share) / (1 - cost)
                quantity = min(math.floor(cash / (entry * (1 + cost))), math.floor(max_loss / per_share))
                if quantity > 0:
                    position = (index, entry, stop, target, quantity)
        if position is not None:
            entered, entry, stop, target, quantity = position
            exit_price = None
            if bar.open <= stop:
                exit_price = bar.open
            elif bar.low <= stop:
                exit_price = stop
            elif bar.high >= target:
                exit_price = target
            elif index - entered >= 14:
                exit_price = bar.close
            if exit_price is not None:
                pnl = quantity * (exit_price * (1 - cost) - entry * (1 + cost))
                cash += pnl
                pnls.append(pnl)
                position = None
        equity.append(cash if position is None else cash + position[4] * (bar.close * (1 - cost) - position[1] * (1 + cost)))
    result = metrics(pnls, equity, capital)
    result["open_trades"] = int(position is not None)
    return result


def validation(frame, signals, settings, *, requested_start=None):
    # Keep earlier history for indicator warm-up, but never count it as test trades.
    warmup = 50 if settings.strategy == "bullish_reversal" else 200
    first_bar = max(warmup, int(frame.date.searchsorted(requested_start))) if requested_start is not None else warmup
    if len(frame) - first_bar < 60:
        return None
    cutoff = first_bar + int((len(frame) - first_bar) * .7)
    args = (settings.capital, settings.max_loss, settings.cost_bps or 0)
    first = simulate(frame, signals, first_bar, cutoff, *args)
    unseen = simulate(frame, signals, cutoff, len(frame), *args)
    verified = (settings.cost_bps is not None and unseen["trades"] >= 10
                and unseen["trades"] + first["trades"] >= settings.min_trades)
    factor = unseen["profit_factor"]
    factor_passes = factor == "∞" or (isinstance(factor, (float, int)) and factor >= settings.min_profit_factor)
    passes = bool(verified and unseen["win_rate"] >= settings.min_win_rate
                  and factor_passes and unseen["expectancy"] > 0 and unseen["max_drawdown_pct"] < settings.max_drawdown)
    return {"development": first, "out_of_sample": unseen, "verified": verified, "passed": passes,
            "cost_bps_per_side": settings.cost_bps, "test_start": str(frame.iloc[first_bar].date)[:10],
            "test_end": str(frame.iloc[-1].date)[:10], "holdout_start": str(frame.iloc[cutoff].date)[:10]}


def reversal_checks(frame):
    if len(frame) < 22:
        return {"Bullish": "Not verified", "Bearish": "Not verified"}
    current, previous = frame.iloc[-1], frame.iloc[-2]
    baseline = frame.iloc[-21:-1]
    volume = pd.notna(current.volume_average) and current.volume >= current.volume_average * 1.2
    outcomes = {}
    for name, direction, pivot in (("Bullish", 1, baseline.loc[baseline.low.idxmin()]),
                                    ("Bearish", -1, baseline.loc[baseline.high.idxmax()])):
        level, prior_level = (current.support, previous.support) if direction == 1 else (current.resistance, previous.resistance)
        price_extreme = current.low < pivot.low if direction == 1 else current.high > pivot.high
        divergence = (direction * (current.rsi - pivot.rsi) > 0 and direction * (current.macd - pivot.macd) > 0)
        reclaim = direction * (previous.close - previous.ema20) <= 0 < direction * (current.close - current.ema20)
        candle = direction * (current.close - current.open) > 0 and direction * (current.close - previous.close) > 0
        structure = direction * (previous.close - prior_level) >= 0 > direction * (current.close - level)
        outcomes[name] = ("FAILED" if structure else "CONFIRMED" if reclaim and candle and volume
                          and direction * (current.macd - current.signal) > 0
                          else "EARLY WARNING" if price_extreme and divergence else "NO SIGNAL")
    return outcomes
