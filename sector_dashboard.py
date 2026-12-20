"""SwingTrade sector-index screening on completed NSE sessions."""

INDICES = {
    "Banking": "Nifty Bank",
    "PSU Banks": "Nifty PSU Bank",
    "Financial Services": "Nifty Fin Service",
    "Pharmaceuticals": "Nifty Pharma",
    "Healthcare": "NIFTY HEALTHCARE",
    "IT": "Nifty IT",
    "Auto": "Nifty Auto",
    "Infrastructure": "Nifty Infra",
    "Defence": "Nifty Ind Defence",
    "Energy": "Nifty Energy",
    "Metals": "Nifty Metal",
    "Chemicals": "Nifty Chemicals",
    "FMCG": "Nifty FMCG",
    "Realty": "Nifty Realty",
    "Consumer Durables": "NIFTY CONSR DURBL",
    "Auto Ancillaries": None,
    "Capital Goods": None,
    "Power": None,
}


def index_metrics(candles, benchmark=None):
    """Calculate index-only metrics on the benchmark's exact session dates."""
    if benchmark is not None:
        aligned = benchmark.tail(64)[["date", "close"]].merge(
            candles[["date", "close"]], on="date", suffixes=("_benchmark", ""), validate="one_to_one"
        )
        if len(aligned) != 64 or aligned.date.iloc[-1] != candles.date.iloc[-1]:
            return None
    if len(candles) < 200:
        return None

    close = candles.close
    price = float(close.iloc[-1])
    averages = {period: float(close.ewm(span=period, adjust=False).mean().iloc[-1])
                for period in (20, 50, 200)}
    returns = {period: float(100 * (price / close.iloc[-period - 1] - 1))
               for period in (5, 21, 63)}
    # Seven equally weighted index checks. Constituent breadth and trading
    # volume require independent inputs and are intentionally excluded here.
    relative = None
    score = None
    if benchmark is not None:
        relative = 100 * float(
            price / aligned.close.iloc[-22]
            - aligned.close_benchmark.iloc[-1] / aligned.close_benchmark.iloc[-22]
        )
        checks = [change > 0 for change in returns.values()]
        checks += [price > average for average in averages.values()]
        checks.append(relative > 0)
        score = round(100 * sum(checks) / len(checks), 1)
    return {
        "as_of": candles.date.iloc[-1].date().isoformat(),
        "close": price,
        "returns": returns,
        "ema": averages,
        "relative_21_pp": relative,
        "index_score": score,
    }
