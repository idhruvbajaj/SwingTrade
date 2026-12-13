"""Shared reversal rules and historical execution for Scanner and Backtest."""
from collections import defaultdict
import math

import numpy as np
import pandas as pd

from strategy import bullish_reversal, metrics, prepare, signal_mask


RULES = {
    "early_reversal": "Early Bullish Reversal",
    "confirmed_reversal": "Confirmed Bullish Reversal",
    "ema_pullback": "EMA 9/20 Trend Pullback",
    "ema_reversal": "EMA 20/50 Trend Reversal",
    "divergence": "RSI and MACD Bullish Divergence",
    "volume_breakout": "Volume Breakout",
    "high_win_pullback": "High Win-Rate Trend Pullback",
    "combined_fundamental": "AI Combined Technical and Fundamental Strategy",
}
TECHNICAL_RULES = tuple(key for key in RULES if key != "combined_fundamental")


def rules(frame):
    prior_close = frame.close.shift()
    bullish = (frame.close > frame.open) & (frame.close > prior_close)
    above_average = (frame.volume_average > 0) & (frame.volume >= frame.volume_average * 1.2)
    improvement = (frame.macd - frame.signal).diff() > 0
    # Compare today's lower low with the lowest preceding bar, using the readings on that same bar.
    low = frame.low.shift()
    preceding_pivot = low.rolling(12).min()
    previous_rsi = pd.Series(np.nan, index=frame.index)
    previous_macd = previous_rsi.copy()
    for offset in reversed(range(1, 13)):
        at_pivot = frame.low.shift(offset).eq(preceding_pivot)
        previous_rsi = previous_rsi.where(~at_pivot, frame.rsi.shift(offset))
        previous_macd = previous_macd.where(~at_pivot, frame.macd.shift(offset))
    divergence = (frame.low < preceding_pivot) & (frame.rsi > previous_rsi) & (frame.macd > previous_macd)
    early = bullish & improvement & (divergence | ((frame.rsi.shift() < 40) & (frame.rsi.diff() > 3)))
    return {
        "early_reversal": early,
        "confirmed_reversal": bullish_reversal(frame),
        "ema_pullback": bullish & (frame.ema9 > frame.ema20) & (frame.ema20 > frame.ema50)
                        & (frame.low <= frame.ema20 + frame.atr * .25) & (frame.close > frame.ema9),
        "ema_reversal": (frame.ema20 > frame.ema50) & (frame.ema20.shift() <= frame.ema50.shift())
                        & (frame.close > frame.ema50) & improvement,
        "divergence": divergence & bullish & improvement,
        "volume_breakout": (frame.close > frame.resistance) & (prior_close <= frame.resistance)
                           & above_average & bullish,
        "high_win_pullback": signal_mask(frame, "trend_pullback"),
    }


def scan_candidate(candles, settings):
    if len(candles) < settings.min_candles:
        return None
    frame = prepare(candles)
    last = frame.iloc[-1]
    if last.close < settings.min_price or (frame.close * frame.volume).tail(20).median() < settings.min_turnover:
        return None
    signals = rules(frame)
    histogram = frame.macd - frame.signal
    volume_ratio = last.volume / last.volume_average if last.volume_average > 0 else None
    up, down = frame.high.diff(), -frame.low.diff()
    positive = up.where((up > down) & (up > 0), 0).ewm(alpha=1/14, adjust=False).mean()
    negative = down.where((down > up) & (down > 0), 0).ewm(alpha=1/14, adjust=False).mean()
    plus_di = 100 * positive.iloc[-1] / last.atr if last.atr > 0 else None
    minus_di = 100 * negative.iloc[-1] / last.atr if last.atr > 0 else None
    confirmed = signals["confirmed_reversal"].tail(3).any() and last.close > last.ema20 and histogram.iloc[-1] > 0
    developing = last.close > last.ema9 and last.rsi >= 45 and histogram.diff().iloc[-1] > 0 and (
        signals["early_reversal"].tail(5).any() or signals["ema_reversal"].tail(3).any()
    )
    early = signals["early_reversal"].tail(3).any() and histogram.diff().iloc[-1] > 0
    if not (confirmed or developing or early):
        return None
    stage = "Confirmed" if confirmed else "Developing" if developing else "Early"
    weekly = candles.groupby(candles.date.dt.to_period("W-FRI")).agg(
        {"date":"last","open":"first","high":"max","low":"min","close":"last","volume":"sum"}).reset_index(drop=True)
    # The last group can still be in progress.
    week = prepare(weekly.iloc[:-1]).iloc[-1] if len(weekly) >= 22 else None
    weekly_trend = "Not verified" if week is None or pd.isna(week.ema20) else ("Bullish" if week.close > week.ema20 else "Bearish")
    categories = {
        "Bullish candle": last.close > last.open,
        "Momentum improving": histogram.diff().iloc[-1] > 0,
        "Price above EMA 20": last.close > last.ema20,
        "Weekly trend bullish": weekly_trend == "Bullish",
        "Positive MACD histogram": histogram.iloc[-1] > 0,
        "RSI above 50": last.rsi > 50,
        "Higher intraday low": last.low > frame.low.iloc[-2],
        "Above 50-day SMA": last.close > last.sma50,
    }
    value = lambda num: round(float(num), 4) if pd.notna(num) and math.isfinite(float(num)) else None
    return {"stage":stage, "technical":sum(bool(flag) for flag in categories.values()) * 5,
            "volume_score":min(10, round(volume_ratio * 5, 1)) if volume_ratio is not None else None,
            "close":value(last.close), "date":str(last.date)[:10],
            "change":value((last.close / frame.close.iloc[-2] - 1) * 100) if frame.close.iloc[-2] > 0 else None,
            "rsi":value(last.rsi), "macd":value(last.macd), "volume_ratio":value(volume_ratio),
            "support":value(last.support), "resistance":value(last.resistance), "weekly_trend":weekly_trend,
            "indicators":{key:value(last[key]) for key in ("ema9","ema20","ema50","ema200","adx","atr")} | {"+DI":value(plus_di),"-DI":value(minus_di)},
            "reasons":[label for label, flag in categories.items() if flag],
            "signal":"WATCHLIST", "fundamental":None,"ai_score":None}


def weekly_candles(candles):
    # Require a completed Friday-ending bucket; conservatively omit the last week if Friday is absent.
    weeks = candles.groupby(candles.date.dt.to_period("W-FRI")).agg(
        {"date":"last","open":"first","high":"max","low":"min","close":"last","volume":"sum"}).reset_index(drop=True)
    if len(weeks) and weeks.date.iloc[-1].weekday() != 4:
        weeks = weeks.iloc[:-1]
    return weeks


def execute(frame, signals, start, end, settings):
    cash = settings.capital
    fee = (settings.cost_bps or 0) / 10000
    open_trades, trades, curve = [], [], []
    trailing = getattr(settings, "trail_atr", None)
    bars = list(frame.itertuples(index=False))
    for idx in range(start, end):
        bar = bars[idx]
        previous = bars[idx - 1]
        if idx > start and signals.iloc[idx - 1] and len(open_trades) < settings.max_positions:
            entry = float(bar.open)
            distance = entry * settings.stop_percent / 100 if settings.stop_percent else previous.atr * settings.atr_multiplier
            stop = entry - distance
            risk = entry * (1 + fee) - stop * (1 - fee)
            allocated = sum(item["qty"] * item["entry"] * (1 + fee) for item in open_trades)
            if entry > 0 and stop > 0 and risk > 0 and math.isfinite(risk):
                qty = min(math.floor((cash - allocated) / (entry * (1 + fee))),
                          math.floor(cash * settings.risk_percent / 100 / risk))
                if qty > 0:
                    open_trades.append({"entry":entry,"stop":stop,"target":(entry*(1+fee)+risk*settings.reward_risk)/(1-fee),
                                        "initial_stop":stop,"qty":qty,"entry_idx":idx,"entry_date":str(bar.date)[:10]})
        remaining = []
        for position in open_trades:
            if bar.open <= position["stop"]:
                exit_price, reason = float(bar.open), "Stop gap"
            elif bar.low <= position["stop"]:
                exit_price, reason = position["stop"], "Stop"
            elif bar.high >= position["target"]:
                exit_price, reason = position["target"], "Target"
            elif idx - position["entry_idx"] + 1 >= settings.holding_days:
                exit_price, reason = float(bar.close), "Time"
            else:
                if trailing and pd.notna(bar.atr):
                    # The new stop is actionable from the following bar only.
                    position["stop"] = max(position["stop"], float(bar.close - trailing * bar.atr))
                remaining.append(position)
                continue
            qty, entry = position["qty"], position["entry"]
            gross = (exit_price - entry) * qty
            costs = (entry + exit_price) * qty * fee
            net = gross - costs
            cash += net
            trades.append({k:v for k,v in position.items() if k != "entry_idx"} | {
                "exit":exit_price,"exit_date":str(bar.date)[:10],"reason":reason,"gross":gross,"costs":costs,"net":net,
                "sessions":idx-position["entry_idx"]+1})
        open_trades = remaining
        equity = cash + sum(item["qty"] * (bar.close*(1-fee)-item["entry"]*(1+fee)) for item in open_trades)
        curve.append({"date":str(bar.date)[:10],"equity":equity})
    net_values = [trade["net"] for trade in trades]
    result = metrics(net_values, [row["equity"] for row in curve], settings.capital)
    peak = settings.capital
    for row in curve:
        peak = max(peak, row["equity"])
        row["drawdown"] = (peak - row["equity"]) / peak * 100
    monthly, annual = defaultdict(float), defaultdict(float)
    win_streak = loss_streak = max_wins = max_losses = 0
    for trade in trades:
        date = trade["exit_date"]
        monthly[date[:7]] += trade["net"]
        annual[date[:4]] += trade["net"]
        win_streak = win_streak + 1 if trade["net"] > 0 else 0
        loss_streak = loss_streak + 1 if trade["net"] < 0 else 0
        max_wins, max_losses = max(max_wins, win_streak), max(max_losses, loss_streak)
    years = (bars[end-1].date - bars[start].date).days / 365.25
    annual_returns = {}
    starting_cash = settings.capital
    for year, profit in sorted(annual.items()):
        annual_returns[year] = profit / starting_cash * 100 if starting_cash > 0 else None
        starting_cash += profit
    returns = pd.Series([settings.capital, *[row["equity"] for row in curve]]).pct_change().replace([np.inf, -np.inf], np.nan).dropna()
    scale = math.sqrt(52 if getattr(settings, "timeframe", "daily") == "weekly" else 252)
    volatility = returns.std()
    downside = math.sqrt(float((returns.clip(upper=0)**2).mean())) if len(returns) else 0
    result.update({"sharpe":float(scale * returns.mean()/volatility) if pd.notna(volatility) and volatility > 0 else None,
        "sortino":float(scale * returns.mean()/downside) if downside > 0 else None,
        "gross_profit":sum(max(0, trade["gross"]) for trade in trades),
        "net_profit":sum(net_values), "costs":sum(trade["costs"] for trade in trades),
        "cagr":((cash/settings.capital)**(1/years)-1)*100 if years > 0 and cash > 0 else None,
        "average_holding":sum(trade["sessions"] for trade in trades)/len(trades) if trades else None,
        "max_win_streak":max_wins,"max_loss_streak":max_losses,"open_positions":len(open_trades),
        "monthly":dict(monthly),"annual":annual_returns,
        "curve":curve,"history":trades})
    return result


def run_backtests(candles, benchmark, settings, start_date):
    if getattr(settings, "timeframe", "daily") == "weekly":
        candles = weekly_candles(candles)
    if len(candles) < 60:
        return []
    frame = prepare(candles)
    start = max(20, int(frame.date.searchsorted(start_date))) if start_date is not None else 20
    length = len(frame) - start
    if length < 60:
        return []
    bounds = [start, start + int(length*.6), start + int(length*.8), len(frame)]
    prepared = rules(frame)
    keys = TECHNICAL_RULES if settings.strategy == "all" else (settings.strategy,)
    benchmark_regime = {}
    if benchmark is not None and len(benchmark):
        average = benchmark.close.rolling(50).mean()
        delta = benchmark.close / average - 1
        benchmark_regime = {str(date)[:10]:("Bullish" if change > .02 else "Bearish" if change < -.02 else "Sideways")
                            for date, change in zip(benchmark.date, delta.shift()) if pd.notna(change)}
    output = []
    for key in keys:
        if key not in prepared:
            output.append({"strategy":key,"name":RULES[key],"decision":"NOT VALIDATED",
                           "reason":"Point-in-time fundamentals and news are unavailable."})
            continue
        splits = {}
        for name, lower, upper in zip(("development", "validation", "out_of_sample"), bounds, bounds[1:]):
            # Restrict signals to the data actually known at the entry date.
            split = execute(frame, prepared[key], lower, upper, settings)
            if benchmark is not None and len(benchmark):
                aligned = benchmark[(benchmark.date >= frame.iloc[lower].date) & (benchmark.date <= frame.iloc[upper-1].date)]
                split["benchmark_return"] = (float(aligned.close.iloc[-1] / aligned.close.iloc[0])-1)*100 if len(aligned) > 1 and aligned.close.iloc[0] > 0 else None
            else:
                split["benchmark_return"] = None
            regimes = {}
            for trade in split["history"]:
                regime = benchmark_regime.get(trade["entry_date"], "Not verified")
                record = regimes.setdefault(regime, {"trades":0, "net":0, "wins":0})
                record["trades"] += 1
                record["net"] += trade["net"]
                record["wins"] += int(trade["net"] > 0)
            split["regimes"] = regimes
            splits[name] = split
        walk_forward = []
        # Fixed rules, disjoint annual test windows; prior bars only warm indicators.
        for year, group in frame.iloc[start:].groupby(frame.date.dt.year):
            lower, upper = int(group.index[0]), int(group.index[-1]) + 1
            if lower == start or upper-lower < (20 if getattr(settings,"timeframe","daily")=="weekly" else 60):
                continue
            fold = execute(frame, prepared[key], lower, upper, settings)
            walk_forward.append({"year":int(year),"from":str(frame.date.iloc[lower])[:10],
                                 "to":str(frame.date.iloc[upper-1])[:10],"trades":fold["trades"],
                                 "return_pct":fold["return_pct"],"drawdown":fold["max_drawdown_pct"]})
        test = splits["out_of_sample"]
        total = sum(split["trades"] for split in splits.values())
        factor = test["profit_factor"]
        sufficient = settings.cost_bps is not None and total >= 30 and test["trades"] >= 10
        viable = sufficient and (factor == "∞" or (isinstance(factor, (int,float)) and factor >= 1.1)) and (
            test["expectancy"] is not None and test["expectancy"] > 0 and test["return_pct"] > 0 and test["max_drawdown_pct"] <= settings.max_drawdown
        )
        decision = "NOT VALIDATED"
        if sufficient:
            decision = ("EXCELLENT" if test["win_rate"] >= 80 else "GOOD") if viable else (
                "MODERATE" if test["net_profit"] > 0 else "WEAK")
        output.append({"strategy":key,"name":RULES[key],"decision":decision,"viable":viable,
                       "score":test["return_pct"] / max(1,test["max_drawdown_pct"]) if viable else None,
                       "splits":splits,"trades":total,"walk_forward":walk_forward})
    if settings.strategy == "all":
        output.append({"strategy":"combined_fundamental","name":RULES["combined_fundamental"],
                       "decision":"NOT VALIDATED","reason":"Point-in-time fundamentals and news are unavailable."})
    return sorted(output,key=lambda item:(item.get("score") is None,-(item.get("score") or 0)))
