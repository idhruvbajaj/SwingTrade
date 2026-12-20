from concurrent.futures import ThreadPoolExecutor
import csv
from collections import OrderedDict
from threading import Lock
from functools import lru_cache
from contextvars import copy_context
from zoneinfo import ZoneInfo
from strategy import NAMES, bullish_reversal, prepare, reversal_checks, signal_mask, validation
from advanced import RULES as ADVANCED_RULES, run_backtests
import os, math, json, datetime, time, re
from typing import Optional, List, Literal
from contextvars import ContextVar
from fastapi import Request
from fastapi.responses import RedirectResponse, JSONResponse
import pandas as pd
import numpy as np
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

import angel_one
import sector_dashboard
import swing_screener
import scanner_verification as verification
import scanner_research as scanner_research

APP_DIR = os.path.dirname(os.path.abspath(__file__))
app = FastAPI(title="SwingTrade AI — Upstox Edition", version="4.0.0")
app.mount("/static", StaticFiles(directory=os.path.join(APP_DIR,"static")), name="static")

UPSTOX_CLIENT_ID=os.getenv("UPSTOX_CLIENT_ID","").strip()
UPSTOX_CLIENT_SECRET=os.getenv("UPSTOX_CLIENT_SECRET","").strip()
UPSTOX_REDIRECT_URI=os.getenv("UPSTOX_REDIRECT_URI","http://127.0.0.1:8000/auth/upstox/callback").strip()
UPSTOX_ACCESS_TOKEN=os.getenv("UPSTOX_ACCESS_TOKEN","").strip()
HOSTED = os.getenv("VERCEL") == "1"
INSTRUMENT_FILE = os.path.join("/tmp" if HOSTED else APP_DIR, "instruments.json")
TOKEN_FILE=os.path.join(APP_DIR,"upstox_token.json")
browser_token = ContextVar("browser_token", default="")
angel_token = ContextVar("angel_token", default="")
market_provider = ContextVar("market_provider", default="upstox")
ANGEL_MARKET_ROUTES = {"/api/analyze", "/api/backtest", "/api/scan", "/api/scan/watchlist", "/api/scan/reversals", "/api/scan/advanced", "/api/scan/advanced/detail", "/api/backtest/advanced", "/api/scan/evidence", "/api/scan/sectors", "/api/scan/swing", "/api/portfolio/quotes", "/api/portfolio/broker-holdings"}
ANGEL_COOKIE = "__Host-swingtrade-angel"


def angel_configured():
    return bool(angel_one.API_KEY and UPSTOX_CLIENT_SECRET)


def provider_name():
    return "Angel One" if market_provider.get() == "angel" else "Upstox"

def cookie_cipher(provider="upstox"):
    import base64, hashlib
    from cryptography.fernet import Fernet
    key = hashlib.sha256((f"swingtrade.{provider}.session:" + UPSTOX_CLIENT_SECRET).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))

@app.middleware("http")
async def hosted_session(request: Request, call_next):
    from cryptography.fernet import InvalidToken
    from fastapi.responses import JSONResponse
    token = ""
    if HOSTED and UPSTOX_CLIENT_SECRET:
        cookie = request.cookies.get("__Host-swingtrade")
        if cookie:
            try:
                token = cookie_cipher().decrypt(cookie.encode(), ttl=86400).decode()
            except InvalidToken:
                pass
    smart_token = ""
    if angel_configured():
        cookie = request.cookies.get(ANGEL_COOKIE)
        if cookie:
            try:
                smart_token = cookie_cipher("angel").decrypt(cookie.encode(), ttl=86400).decode()
            except InvalidToken:
                pass
    selected = "angel" if request.headers.get("X-SwingTrade-Provider") == "angel" else "upstox"
    context = browser_token.set(token)
    angel_context = angel_token.set(smart_token)
    provider_context = market_provider.set(selected)
    try:
        path = request.url.path
        public_routes = ("/api/health", "/api/logout", "/api/angel/session")
        if path in ANGEL_MARKET_ROUTES and selected == "angel" and not smart_token:
            return JSONResponse({"detail": "Connect Angel One in the gear menu to continue."},
                                status_code=401, headers={"Cache-Control": "no-store"})
        requires_upstox = not (path in ANGEL_MARKET_ROUTES and selected == "angel")
        if HOSTED and path.startswith("/api/") and path not in public_routes and requires_upstox and not token:
            return JSONResponse({"detail": "Connect Upstox to continue."}, status_code=401,
                                headers={"Cache-Control": "no-store"})
        response = await call_next(request)
        if HOSTED and request.url.path.startswith(("/auth/", "/api/")):
            response.headers["Cache-Control"] = "no-store"
        return response
    finally:
        market_provider.reset(provider_context)
        angel_token.reset(angel_context)
        browser_token.reset(context)

_OAUTH_STATE=None
FMP_KEY=os.getenv("FMP_API_KEY","").strip()
_SESSION=None
_SESSION_DAY=None

def read_access_token():
    if HOSTED: return browser_token.get()
    if UPSTOX_ACCESS_TOKEN: return UPSTOX_ACCESS_TOKEN
    try:
        with open(TOKEN_FILE,encoding="utf-8") as f: return str(json.load(f).get("access_token","")).strip()
    except Exception: return ""

def upstox_headers():
    token=read_access_token()
    if not token: raise RuntimeError("Upstox is not connected. Click Connect Upstox and complete secure login.")
    return {"Authorization":f"Bearer {token}","Accept":"application/json","Content-Type":"application/json"}

def upstox_get(url, params=None, *, timeout=25):
    import requests
    r=requests.get(url,headers=upstox_headers(),params=params,timeout=timeout)
    if r.status_code==401: raise RuntimeError("Upstox access token expired. Please connect to Upstox again.")
    if not r.ok: raise RuntimeError(f"Upstox API error {r.status_code}: {r.text[:500]}")
    payload=r.json()
    if payload.get("status") not in (None,"success"): raise RuntimeError("Upstox API error: "+str(payload)[:500])
    return payload

def load_instruments():
    try:
        with open(INSTRUMENT_FILE,encoding="utf-8") as f: return json.load(f)
    except Exception: return {}

def available_instruments():
    universe = load_instruments()
    if HOSTED and not universe:
        import_upstox_instruments()
        universe = load_instruments()
    return universe

def resolve_instrument(symbol,exchange):
    return available_instruments().get(f"{exchange.upper()}:{symbol.upper()}")

def angel_instrument(symbol, exchange, instrument):
    token = angel_one.instrument_token(exchange, symbol, instrument)
    if not token:
        raise angel_one.AngelError("Listing was not found in Angel One’s instrument list.")
    return token


def candle_df(symbol,exchange,inst, *, timeout=25, days=1900, end_date=None):
    if market_provider.get() == "angel":
        token = angel_instrument(symbol, exchange, inst)
        segment = "NSE" if inst["instrument_key"].startswith("NSE_INDEX|") else exchange
        rows = angel_one.candles(angel_token.get(), segment, token, timeout, days=days, end_date=end_date)
    else:
        from urllib.parse import quote
        end = end_date or datetime.datetime.now(ZoneInfo("Asia/Kolkata")).date()
        start = end - datetime.timedelta(days=days)
        key = quote(str(inst["instrument_key"]), safe="")
        url = f"https://api.upstox.com/v3/historical-candle/{key}/days/1/{end.isoformat()}/{start.isoformat()}"
        result = upstox_get(url, timeout=timeout)
        rows = (result.get("data") or {}).get("candles")
    if not isinstance(rows, list) or not rows:
        raise RuntimeError(f"{provider_name()} returned no daily candles for this instrument.")
    df=pd.DataFrame(rows,columns=["date","open","high","low","close","volume","oi"][:len(rows[0])])
    df["date"]=pd.to_datetime(df["date"],errors="coerce",utc=True).dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    for c in ["open","high","low","close","volume"]: df[c]=pd.to_numeric(df[c],errors="coerce")
    return df.dropna(subset=["date","open","high","low","close","volume"]).sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)

def get_ltp(inst, symbol=None, exchange=None):
    if market_provider.get() == "angel":
        token = angel_instrument(symbol, exchange, inst)
        quotes = angel_one.quotes(angel_token.get(), {exchange: [token]})
        row = next(iter(quotes), {})
        if financial_number(row.get("ltp")) is None:
            raise angel_one.AngelError("Angel One did not return a last traded price.")
        return {"last_price": row["ltp"], "exchTradeTime": angel_one.timestamp(row.get("exchTradeTime"))}
    result=upstox_get("https://api.upstox.com/v3/market-quote/ltp",params={"instrument_key":inst["instrument_key"]})
    data=result.get("data") or {}; quote=next(iter(data.values()),None)
    if not quote or quote.get("last_price") is None: raise RuntimeError("Upstox LTP response did not contain a last price.")
    return quote

def import_upstox_instruments():
    import requests, gzip
    url="https://assets.upstox.com/market-quote/instruments/exchange/complete.json.gz"
    r=requests.get(url,timeout=60); r.raise_for_status()
    rows=json.loads(gzip.decompress(r.content).decode("utf-8")); universe={}
    for row in rows:
        ex=row.get("exchange")
        if ex not in ("NSE","BSE") or row.get("instrument_type")!="EQ": continue
        sym=(row.get("trading_symbol") or "").upper(); key=row.get("instrument_key")
        if sym and key:
            universe[f"{ex}:{sym}"]={"instrument_key":key,"tradingsymbol":sym,"name":row.get("name","")}
    if not universe: raise RuntimeError("No NSE/BSE equity instruments found in Upstox instrument master.")
    import tempfile
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=os.path.dirname(INSTRUMENT_FILE), delete=False) as f:
        temporary_path = f.name
        try:
            json.dump(universe, f)
        except Exception:
            os.unlink(temporary_path)
            raise
    try:
        os.replace(temporary_path, INSTRUMENT_FILE)
    finally:
        if os.path.exists(temporary_path):
            os.unlink(temporary_path)
    return len(universe)

def rsi(s,n=14):
    d=s.diff(); up=d.clip(lower=0).ewm(alpha=1/n,adjust=False).mean()
    dn=(-d.clip(upper=0)).ewm(alpha=1/n,adjust=False).mean()
    return 100-100/(1+up/dn.replace(0,np.nan))

def indicators(df):
    d=df.copy(); c=d.close
    d["ema9"]=c.ewm(span=9,adjust=False).mean(); d["ema21"]=c.ewm(span=21,adjust=False).mean()
    for n in [20,50,100,200]: d[f"sma{n}"]=c.rolling(n).mean()
    d["rsi"]=rsi(c)
    e12=c.ewm(span=12,adjust=False).mean(); e26=c.ewm(span=26,adjust=False).mean()
    d["macd"]=e12-e26; d["signal"]=d.macd.ewm(span=9,adjust=False).mean()
    d["volavg"]=d.volume.rolling(20).mean()
    # ADX (Wilder-style rolling approximation)
    up=d.high.diff(); down=-d.low.diff()
    plus_dm=np.where((up>down)&(up>0),up,0.0); minus_dm=np.where((down>up)&(down>0),down,0.0)
    tr=pd.concat([d.high-d.low,(d.high-d.close.shift()).abs(),(d.low-d.close.shift()).abs()],axis=1).max(axis=1)
    atr=tr.ewm(alpha=1/14,adjust=False).mean()
    pdi=100*pd.Series(plus_dm,index=d.index).ewm(alpha=1/14,adjust=False).mean()/atr.replace(0,np.nan)
    mdi=100*pd.Series(minus_dm,index=d.index).ewm(alpha=1/14,adjust=False).mean()/atr.replace(0,np.nan)
    d["adx"]=(100*(pdi-mdi).abs()/(pdi+mdi).replace(0,np.nan)).ewm(alpha=1/14,adjust=False).mean()
    d["plus_di"]=pdi; d["minus_di"]=mdi
    mid=c.rolling(20).mean(); sd=c.rolling(20).std()
    d["bb_upper"]=mid+2*sd; d["bb_lower"]=mid-2*sd
    # Supertrend approximation
    hl2=(d.high+d.low)/2; ub=hl2+3*atr; lb=hl2-3*atr
    st=pd.Series(index=d.index,dtype=float); direction=pd.Series(index=d.index,dtype=int)
    for i in range(len(d)):
        if i==0: st.iloc[i]=ub.iloc[i]; direction.iloc[i]=-1
        else:
            if c.iloc[i]>ub.iloc[i-1]: direction.iloc[i]=1
            elif c.iloc[i]<lb.iloc[i-1]: direction.iloc[i]=-1
            else: direction.iloc[i]=direction.iloc[i-1]
            st.iloc[i]=lb.iloc[i] if direction.iloc[i]==1 else ub.iloc[i]
    d["supertrend"]=st; d["st_dir"]=direction
    return d

def technical_analysis(df):
    d=indicators(df); x=d.iloc[-1]; prev=d.iloc[-2]
    score=50; reasons=[]
    checks=[
      (pd.notna(x.sma20) and x.close>x.sma20,7,"Price above 20-day SMA"),
      (pd.notna(x.sma50) and x.close>x.sma50,8,"Price above 50-day SMA"),
      (pd.notna(x.sma200) and x.close>x.sma200,8,"Price above 200-day SMA"),
      (x.ema9>x.ema21,7,"EMA 9 above EMA 21"),
      (x.macd>x.signal,7,"MACD above signal"),
      (x.st_dir==1,5,"Supertrend bullish"),
      (pd.notna(x.adx) and x.adx>20 and x.plus_di>x.minus_di,5,"ADX confirms positive directional trend"),
      (pd.notna(x.volavg) and x.volavg>0 and x.volume>=1.5*x.volavg,5,"Volume at least 1.5x 20-day average"),
    ]
    for ok,pts,label in checks:
        if ok: score+=pts; reasons.append(label)
        else: score-=max(2,pts//2)
    if pd.notna(x.rsi):
        if 50<=x.rsi<=68: score+=8; reasons.append("RSI in constructive momentum zone")
        elif x.rsi>75: score-=10; reasons.append("RSI overbought; avoid chasing")
        elif x.rsi<30: score+=1; reasons.append("RSI oversold; wait for reversal confirmation")
        elif x.rsi<45: score-=3
    score=int(max(0,min(100,score)))
    support=float(d.low.tail(20).min()); resistance=float(d.high.tail(20).max())
    return {"score":score,"rsi":round(float(x.rsi),2) if pd.notna(x.rsi) else None,
      "macd":round(float(x.macd),3),"macd_signal":round(float(x.signal),3),
      "ema9":round(float(x.ema9),2),"ema21":round(float(x.ema21),2),
      "sma20":round(float(x.sma20),2) if pd.notna(x.sma20) else None,
      "sma50":round(float(x.sma50),2) if pd.notna(x.sma50) else None,
      "sma200":round(float(x.sma200),2) if pd.notna(x.sma200) else None,
      "adx":round(float(x.adx),2) if pd.notna(x.adx) else None,
      "supertrend":"Bullish" if x.st_dir==1 else "Bearish",
      "bb_upper":round(float(x.bb_upper),2) if pd.notna(x.bb_upper) else None,
      "bb_lower":round(float(x.bb_lower),2) if pd.notna(x.bb_lower) else None,
      "support":round(support,2),"resistance":round(resistance,2),
      "volume":int(x.volume),"avg_volume_20d":int(x.volavg) if pd.notna(x.volavg) else None,
      "reasons":reasons,"date":str(x.date),
      "chart":[{"date":str(z.date)[:10],"close":round(float(z.close),2)} for z in d.tail(100).itertuples()],
      "last_close":round(float(x.close),2)}

def financial_number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(str(value).replace(",", "").strip().removesuffix("%"))
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def statement_values(rows, label, aliases, period=None):
    for row in rows:
        if isinstance(row, dict) and str(row.get(label, "")).strip().casefold() in aliases:
            for record in row.get("history") or []:
                if isinstance(record, dict) and (not period or period == record.get("period")):
                    value = financial_number(record.get("value"))
                    if value is not None:
                        return value, record.get("period")
    return None, None


def fundamentals(symbol, exchange, instrument, *, extended=False):
    if market_provider.get() == "angel" and not read_access_token() and not FMP_KEY:
        return {"available": False, "reason": "Connect Upstox for company fundamentals."}
    isin = instrument.get("isin") or instrument.get("instrument_key", "").partition("|")[2]
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", isin):
        return fmp_fundamentals(symbol, exchange) if FMP_KEY else {
            "available": False, "reason": "The instrument has no valid ISIN for company fundamentals."
        }

    def fetch(endpoint, empty, params=None):
        try:
            payload = upstox_get(f"https://api.upstox.com/v2/fundamentals/{isin}/{endpoint}", params, timeout=6)
            data = payload.get("data")
            return data if isinstance(data, type(empty)) else empty
        except (RuntimeError, ValueError, OSError):
            return empty

    ratios = {row["name"]: financial_number(row.get("company_value"))
              for row in fetch("key-ratios", []) if isinstance(row, dict) and isinstance(row.get("name"), str)}
    income = fetch("income-statement", {}, {"type": "consolidated", "time_period": "yearly", "fs": "true"})
    rows = income.get("income_statement") or []
    revenue, revenue_period = statement_values(rows, "category", {"revenue"})
    profit, profit_period = statement_values(rows, "category", {"net_profit"})
    period = profit_period or revenue_period
    if period and revenue_period != period:
        revenue, _ = statement_values(rows, "category", {"revenue"}, period)
    eps, _ = statement_values(income.get("full_statement") or [], "particular", {"eps - basic", "basic eps"}, period)

    balance = fetch("balance-sheet", {}, {"type": "consolidated", "fs": "true"})
    balance_rows = balance.get("full_statement") or []
    debt, balance_period = statement_values(balance_rows, "particular", {"total debt", "total borrowings"}, period)
    equity, _ = statement_values(balance_rows, "particular",
        {"total equity", "total shareholders' equity", "total shareholder equity", "shareholders' funds"}, balance_period
    )
    debt_equity = debt / equity if debt is not None and equity is not None and equity > 0 and balance_period else None
    profile = fetch("profile", {})
    roe = ratios.get("ROE")
    values = {"pe": ratios.get("P/E"), "pb": ratios.get("P/B"), "roe": roe / 100 if roe is not None else None,
              "debt_equity": debt_equity, "revenue": revenue, "net_income": profit, "eps": eps}
    if not any(value is not None for value in values.values()):
        if FMP_KEY:
            fallback = fmp_fundamentals(symbol, exchange)
            if fallback.get("available"):
                return fallback
        return {"available": False, "company": instrument.get("name"), "sector": profile.get("sector"),
                "reason": "Upstox did not return financial figures for this listing. Reconnect and retry if your session expired."}
    result = {"available": True, "source": "Upstox", "company": instrument.get("name"),
              "sector": profile.get("sector"), "period": period, "units": income.get("units_in"), **values}
    if extended:
        result["roce"] = ratios.get("ROCE")
        result["ev_ebitda"] = ratios.get("EV/EBITDA")
        quarterly = fetch("income-statement", {}, {"type": "consolidated", "time_period": "quarterly"})
        cash = fetch("cash-flow", {}, {"type": "consolidated", "fs": "true"})
        result["operating_cash_flow"], result["cash_flow_period"] = statement_values(
            cash.get("cash_flow") or [], "category", {"operating"}, period
        )
        result["statement_history"] = {
            "Annual": income.get("income_statement") or [],
            "Quarterly": quarterly.get("income_statement") or [],
        }
    if FMP_KEY:
        result["news"] = fmp_fundamentals(symbol, exchange, news_only=True).get("news", [])
    return result


def fmp_fundamentals(symbol,exchange, *, news_only=False):
    if not FMP_KEY: return {"available":False,"reason":"The optional fundamentals provider is not configured."}
    ticker=symbol.upper()+(".NS" if exchange.upper()=="NSE" else ".BO")
    def get(ep):
        import requests
        r=requests.get("https://financialmodelingprep.com/stable/"+ep,params={"symbol":ticker,"apikey":FMP_KEY},timeout=15)
        return r.json() if r.ok else []
    try:
        if news_only:
            news = get("news/stock")
            return {"news": news[:5] if isinstance(news, list) else []}
        p=get("profile"); inc=get("income-statement"); rat=get("ratios"); news=get("news/stock")
        p=p[0] if isinstance(p,list) and p else {}; inc=inc[0] if isinstance(inc,list) and inc else {}; rat=rat[0] if isinstance(rat,list) and rat else {}
        return {"available":bool(inc or rat),"source":"Financial Modeling Prep","company":p.get("companyName"),"sector":p.get("sector"),
          "industry":p.get("industry"),"pe":rat.get("priceToEarningsRatio"),"pb":rat.get("priceToBookRatio"),
          "roe":rat.get("returnOnEquity"),"debt_equity":rat.get("debtToEquityRatio"),
          "revenue":inc.get("revenue"),"net_income":inc.get("netIncome"),"eps":inc.get("eps"),
          "news":news[:5] if isinstance(news,list) else []}
    except Exception: return {"available":False,"reason":"The optional fundamentals provider did not return data."}

def make_plan(price,ta,capital,risk_pct,days):
    support=float(ta.get("support") or price*.95)
    stop=min(support,price*.95)
    if stop<=0 or stop>=price: stop=price*.95
    per=max(price-stop,price*.005)
    budget=capital*max(0,min(risk_pct,2))/100
    risk_qty=math.floor(budget/per) if per else 0
    affordable_qty=math.floor(max(0,capital)/price) if price>0 else 0
    qty=max(0,min(risk_qty,affordable_qty))
    return {"entry":round(price,2),"stop_loss":round(stop,2),
      "target1":round(price+2*per,2),"target2":round(price+3*per,2),
      "risk_reward":2.0,"risk_budget":round(budget,2),
      "suggested_quantity":qty,"estimated_position_value":round(qty*price,2),
      "max_loss_at_stop":round(qty*per,2),"holding_days":days}

def analyze_one(symbol,exchange,inst,capital=100000,risk_pct=1,days=15,technical=None):
    ta=technical if technical is not None else technical_analysis(candle_df(symbol,exchange,inst))
    f=fundamentals(symbol,exchange,inst)
    qd=get_ltp(inst, symbol, exchange) if market_provider.get() == "angel" else get_ltp(inst); price=float(qd.get("last_price") or ta["last_close"])
    prev=ta["last_close"]; chg=(price-prev)/prev*100 if prev else 0
    fscore=None
    core=[f.get("roe"),f.get("debt_equity"),f.get("pe"),f.get("net_income")]
    if f.get("available") and all(isinstance(v,(int,float)) for v in core):
        fscore=40
        fscore+=20 if f["roe"]>=0.12 else (8 if f["roe"]>0 else 0)
        fscore+=15 if 0<=f["debt_equity"]<0.75 else (7 if f["debt_equity"]<1.5 else 0)
        fscore+=15 if 0<f["pe"]<35 else (5 if 0<f["pe"]<60 else 0)
        fscore+=10 if f["net_income"]>0 else 0
        fscore=min(100,fscore)
    plan=make_plan(price,ta,capital,risk_pct,days)
    bullish_structure=(ta["sma50"] is not None and price>ta["sma50"] and ta["rsi"] is not None and 50<=ta["rsi"]<=68)
    verdict="BUY CANDIDATE" if ta["score"]>=75 and fscore is not None and fscore>=65 and bullish_structure and plan["suggested_quantity"]>0 else ("AVOID" if ta["score"]<35 else "WAIT / HOLD")
    return {"symbol":symbol,"exchange":exchange,"company":f.get("company") or symbol,"price":round(price,2),
      "change_pct":round(chg,2),"data_timestamp":qd.get("exchTradeTime") or qd.get("exchFeedTime"),
      "data_source":provider_name(),"technical":ta,"fundamental":f,"fundamental_score":fscore,
      "verdict":verdict,"trade_plan":plan}

class ResearchFilters(BaseModel):
    strategy: Literal["standard", "high", "trend_pullback", "trend_following", "support_pullback", "breakout", "combined", "bullish_reversal"] | None = None
    horizon: Literal["intraday", "swing", "medium", "long"] = "swing"
    min_trades: int = Field(default=30, ge=30, le=500)
    min_profit_factor: float = Field(default=1.1, ge=1.1, le=100)
    max_drawdown: float = Field(default=15, gt=0, le=100)
    capital: float = Field(default=100000, gt=0)
    max_loss: float = Field(default=1000, gt=0)
    cost_bps: float | None = Field(default=None, ge=0, le=500)
    min_win_rate: float = Field(default=80, ge=0, le=100)

class AnalyzeRequest(ResearchFilters):
    symbol:str; exchange:str="NSE"; risk_pct:float=1; holding_days:int=15
    company: str = Field(default="", max_length=120)
    risk_tolerance: Literal["conservative", "moderate", "high"] = "moderate"
    holding: bool = False
    quantity: int | None = Field(default=None, gt=0)
    average_price: float | None = Field(default=None, gt=0)
class ScanRequest(ResearchFilters):
    exchange:str="NSE"; risk_pct:float=1; holding_days:int=15; limit:int=10
    offset: int = 0

class WatchlistScanRequest(ResearchFilters):
    exchange: str = "BOTH"
    symbols: list[str] = Field(min_length=1, max_length=10)


class ListingRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=24, pattern=r"^[A-Z0-9][A-Z0-9&._-]*$")
    exchange: Literal["NSE", "BSE"]


class PortfolioQuoteRequest(BaseModel):
    listings: list[ListingRequest] = Field(min_length=1, max_length=50)


class EvidenceRequest(ListingRequest):
    sector_index: str | None = Field(default=None, max_length=55, pattern=r"^Nifty [A-Za-z0-9 &-]+$")


class BacktestRequest(ResearchFilters):
    symbol:str
    exchange:str="NSE"
    lookback_days:int=365
    initial_capital:float=100000

@app.get("/")
def home(): return FileResponse(os.path.join(APP_DIR,"static","index.html"))

@app.get("/manifest.webmanifest")
def pwa_manifest():
    return FileResponse(os.path.join(APP_DIR,"static","manifest.webmanifest"), media_type="application/manifest+json")

@app.get("/sw.js")
def service_worker():
    return FileResponse(os.path.join(APP_DIR,"static","sw.js"), media_type="application/javascript", headers={"Cache-Control":"no-cache", "Service-Worker-Allowed":"/"})
@app.get("/api/health")
def health():
    return {"status":"ok","broker":"Upstox","credentials_configured":bool(UPSTOX_CLIENT_ID and UPSTOX_CLIENT_SECRET),
            "connected":bool(read_access_token()), "hosted":HOSTED,"fundamentals_configured":bool(read_access_token() or FMP_KEY),
            "universe_size":len(load_instruments()),
            "angel_configured":angel_configured(), "angel_connected":bool(angel_token.get())}

def ensure_same_origin(request):
    origin = request.headers.get("origin")
    if origin != str(request.base_url).rstrip("/"):
        raise HTTPException(403, "Open the SwingTrade dashboard directly to manage the Angel One connection.")


@app.post("/api/angel/session")
async def angel_session(request: Request):
    from starlette.concurrency import run_in_threadpool

    ensure_same_origin(request)
    if not angel_configured():
        raise HTTPException(503, "Angel One is awaiting server configuration.")
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "Use the SwingTrade sign-in form.")
    try:
        body = await request.json()
        client, pin, totp = (body.get(key, "") for key in ("client_code", "pin", "totp"))
        if not all(isinstance(value, str) for value in (client, pin, totp)):
            raise ValueError
        if not (re.fullmatch(r"[A-Za-z0-9]{2,24}", client)
                and re.fullmatch(r"[0-9]{4,8}", pin) and re.fullmatch(r"[0-9]{6}", totp)):
            raise ValueError
    except (ValueError, AttributeError):
        raise HTTPException(422, "Enter a valid Angel One client code, PIN, and six-digit TOTP.") from None
    try:
        token = await run_in_threadpool(angel_one.login, client, pin, totp)
    except angel_one.AngelError as error:
        raise HTTPException(401, str(error)) from None
    response = JSONResponse({"connected": True}, headers={"Cache-Control": "no-store"})
    response.set_cookie(ANGEL_COOKIE, cookie_cipher("angel").encrypt(token.encode()).decode(),
                        max_age=86400, secure=True, httponly=True, samesite="lax")
    return response


@app.delete("/api/angel/session")
def disconnect_angel(request: Request):
    ensure_same_origin(request)
    response = JSONResponse({"connected": False}, headers={"Cache-Control": "no-store"})
    response.delete_cookie(ANGEL_COOKIE, secure=True, httponly=True)
    return response


@app.get("/auth/upstox/login")
def upstox_login():
    from fastapi.responses import RedirectResponse
    from urllib.parse import urlencode
    import secrets
    global _OAUTH_STATE
    if not UPSTOX_CLIENT_ID or not UPSTOX_CLIENT_SECRET or (HOSTED and not UPSTOX_REDIRECT_URI.startswith("https://")):
        raise HTTPException(503, "Upstox connection is awaiting configuration.")
    state=secrets.token_urlsafe(24)
    if not HOSTED: _OAUTH_STATE = state
    params={"response_type":"code","client_id":UPSTOX_CLIENT_ID,"redirect_uri":UPSTOX_REDIRECT_URI,"state":state}
    response = RedirectResponse("https://api.upstox.com/v2/login/authorization/dialog?"+urlencode(params))
    if HOSTED:
        response.set_cookie("__Host-swingtrade-state", state, max_age=600, secure=True, httponly=True, samesite="lax")
    return response

@app.get("/auth/upstox/callback")
def upstox_callback(request: Request, code:str="",state:str="",error:str=""):
    from fastapi.responses import HTMLResponse
    global _OAUTH_STATE
    if error: return HTMLResponse("<h2>Upstox login was not completed.</h2>",status_code=400)
    from secrets import compare_digest
    expected_state = request.cookies.get("__Host-swingtrade-state") if HOSTED else _OAUTH_STATE
    if not code or not expected_state or not compare_digest(state.encode(), expected_state.encode()):
        raise HTTPException(400,"Invalid or expired OAuth state. Start Connect Upstox again.")
    _OAUTH_STATE=None
    import requests
    data={"code":code,"client_id":UPSTOX_CLIENT_ID,"client_secret":UPSTOX_CLIENT_SECRET,
          "redirect_uri":UPSTOX_REDIRECT_URI,"grant_type":"authorization_code"}
    r=requests.post("https://api.upstox.com/v2/login/authorization/token",data=data,
        headers={"accept":"application/json","Content-Type":"application/x-www-form-urlencoded"},timeout=25)
    if not r.ok: raise HTTPException(502,"Upstox token exchange failed. Start Connect Upstox again.")
    token=r.json().get("access_token")
    if not token: raise HTTPException(502,"Upstox response did not contain an access token.")
    if HOSTED:
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie("__Host-swingtrade-state", secure=True, httponly=True)
        response.set_cookie("__Host-swingtrade", cookie_cipher().encrypt(token.encode()).decode(),
                            max_age=86400, secure=True, httponly=True, samesite="lax")
        return response
    with open(TOKEN_FILE,"w",encoding="utf-8") as f: json.dump({"access_token":token,"saved_at":datetime.datetime.now().isoformat()},f)
    try: os.chmod(TOKEN_FILE,0o600)
    except Exception: pass
    return HTMLResponse("<h2>Upstox connected successfully.</h2><p>Return to SwingTrade AI.</p><script>setTimeout(()=>location.href='/',1500)</script>")

@app.post("/api/instruments/refresh")
def refresh_instruments():
    try: return {"status":"ok","count":import_upstox_instruments(),"message":"Latest Upstox NSE/BSE equity instrument master imported."}
    except Exception as e: raise HTTPException(502,str(e))

@app.post("/api/logout")
def logout_upstox():
    if HOSTED:
        from fastapi.responses import JSONResponse
        response = JSONResponse({"status": "ok"})
        response.delete_cookie("__Host-swingtrade", secure=True, httponly=True)
        return response
    try:
        if os.path.exists(TOKEN_FILE): os.remove(TOKEN_FILE)
    except Exception as e: raise HTTPException(500,str(e))
    return {"status":"ok","message":"Local Upstox token removed."}

def research_exchanges(exchange):
    market = exchange.upper()
    if market == "BOTH":
        return ("NSE", "BSE")
    if market not in ("NSE", "BSE"):
        raise HTTPException(400, "Choose NSE, BSE, or both.")
    return (market,)


def market_snapshot(exchange, instrument, candles, symbol=None):
    if market_provider.get() == "angel":
        token = angel_instrument(symbol, exchange, instrument)
        quotes = angel_one.quotes(angel_token.get(), {exchange: [token]}, timeout=8)
        quote = next(iter(quotes), {})
        ltp = financial_number(quote.get("ltp"))
        return {
            "ltp": ltp, "price": ltp, "price_kind": "Last traded price", "market_status": "Not verified",
            "quote_time": angel_one.timestamp(quote.get("exchFeedTime")),
            "last_trade_time": angel_one.timestamp(quote.get("exchTradeTime")),
            "previous_close": financial_number(quote.get("close")), "high": financial_number(quote.get("high")),
            "low": financial_number(quote.get("low")), "volume": financial_number(quote.get("tradeVolume")),
            "vwap": financial_number(quote.get("avgPrice")), "source": "Angel One · Full Market Data",
        }
    try:
        status = upstox_get(f"https://api.upstox.com/v2/market/status/{exchange}", timeout=6)["data"]["status"]
    except (RuntimeError, OSError, ValueError, KeyError, TypeError):
        status = None
    try:
        quotes = upstox_get("https://api.upstox.com/v3/market-quote/quotes",
                            {"instrument_key": instrument["instrument_key"]}, timeout=8)
        quote = next(iter(quotes.get("data", {}).values()), {})
    except (RuntimeError, OSError, ValueError):
        quote = {}
    closed = status in {"NORMAL_CLOSE", "CLOSED", "POST_CLOSE", "PRE_OPEN", "PRE_OPEN_START", "PRE_OPEN_END", "CLOSING_END"}
    today = datetime.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    completed = candles[candles.date.dt.date < today]
    if closed and datetime.datetime.now(ZoneInfo("Asia/Kolkata")).hour >= 16:
        completed = candles[candles.date.dt.date <= today]
    last = completed.iloc[-1] if not completed.empty else None
    price = financial_number(quote.get("last_price"))
    ohlc = quote.get("ohlc") or {}
    trade_time = quote.get("last_trade_time")
    if trade_time and str(trade_time).isdigit():
        try:
            trade_time = datetime.datetime.fromtimestamp(int(trade_time) / 1000, ZoneInfo("Asia/Kolkata")).isoformat()
        except (ValueError, OverflowError, OSError):
            trade_time = None
    return {
        "ltp": price, "price": float(last.close) if closed and last is not None else price,
        "price_kind": "Completed daily close" if closed and last is not None else "Last traded price",
        "market_status": "Open" if status == "NORMAL_OPEN" else ("Closed" if closed else "Not verified"),
        "exchange_status": status, "quote_time": quote.get("timestamp"), "last_trade_time": trade_time,
        "close_date": str(last.date)[:10] if closed and last is not None else None,
        "previous_close": financial_number(quote.get("prev_close_price")),
        "high": financial_number(ohlc.get("high")), "low": financial_number(ohlc.get("low")),
        "volume": financial_number(quote.get("volume")), "vwap": financial_number(quote.get("average_price")),
        "source": "Upstox · Full Market Quotes V3 / Exchange Status / historical candles",
    }


def completed_timeframes(candles):
    today = pd.Timestamp(datetime.datetime.now(ZoneInfo("Asia/Kolkata")).date())
    daily = candles[candles.date < today]
    frames = {"daily": daily}
    for name, period in (("weekly", "W-FRI"), ("monthly", "M")):
        history = daily[daily.date.dt.to_period(period) < today.to_period(period)].copy()
        if not history.empty:
            frames[name] = history.groupby(history.date.dt.to_period(period)).agg(
                {"date": "last", "open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
            ).reset_index(drop=True)
    keys = ("close", "ema9", "ema20", "ema50", "ema200", "sma20", "sma50", "sma100", "sma200", "rsi", "macd",
            "adx", "atr", "bb_upper", "bb_lower", "volume_average", "support", "resistance", "week52_high", "week52_low")
    result = {}
    for name, history in frames.items():
        if history.empty:
            continue
        last = prepare(history).iloc[-1]
        result[name] = {"date": str(last.date)[:10], **{
            key: financial_number(last[key]) for key in keys if name == "daily" or not key.startswith("week52")
        }}
    return result


def strict_research(symbol, exchange, instrument, req, candles):
    frame = prepare(candles[candles.date.dt.date < datetime.datetime.now(ZoneInfo("Asia/Kolkata")).date()])
    if len(frame) < 2:
        raise RuntimeError("Not enough completed daily candles for analysis.")
    signals = signal_mask(frame, req.strategy)
    history = validation(frame, signals, req)
    technical = technical_analysis(frame)
    market = market_snapshot(exchange, instrument, candles, symbol) if market_provider.get() == "angel" else market_snapshot(exchange, instrument, candles)
    financials = fundamentals(symbol, exchange, instrument, extended=True)
    bullish = frame.iloc[-1].ema20 > frame.iloc[-1].ema50 > frame.iloc[-1].ema200
    bearish = frame.iloc[-1].ema20 < frame.iloc[-1].ema50 < frame.iloc[-1].ema200
    position = None
    holding = getattr(req, "holding", False)
    if holding:
        price = market["ltp"] if market["market_status"] == "Open" else market["price"]
        position = {"quantity": req.quantity, "average_price": req.average_price,
                    "market_value": round(req.quantity * price, 2) if price is not None else None,
                    "unrealized_pnl": round(req.quantity * (price - req.average_price), 2) if price is not None else None}
    gaps = ["Point-in-time sector, benchmark and company-event checks are not verified.",
            "Historical test covers this listing’s available candles; historical universe survivorship was not verified."]
    if req.horizon == "intraday":
        gaps.append("Intraday candles were not checked.")
    if not history or not history["verified"]:
        gaps.append("BACKTEST NOT POSSIBLE – WIN RATE NOT VERIFIED: cost assumptions or a sufficient closed-trade sample are unavailable.")
    elif not history["passed"]:
        gaps.append("The out-of-sample results fail one or more required performance thresholds.")
    if not financials.get("available"):
        gaps.append("Company fundamentals are not verified.")
    if market["price"] is None:
        gaps.append("The current price is not verified.")
    timeframes = completed_timeframes(candles)
    weekly = timeframes.get("weekly", {})
    weekly_trend = weekly.get("ema20") is not None and weekly.get("ema50") is not None and weekly["ema20"] > weekly["ema50"]
    supportive = bullish and weekly_trend and financials.get("net_income") is not None and financials["net_income"] > 0
    action = "HOLD" if holding and supportive and market["price"] is not None and req.horizon != "intraday" else ("WAIT" if holding else "NO TRADE")
    if action == "HOLD":
        gaps.insert(0, "Daily and weekly trends are supportive and the latest annual net income is positive. Review unverified risks before adding exposure.")
    if holding and bearish:
        gaps.insert(0, "The daily moving-average trend is bearish. Review exposure and verify events before acting.")
    return {
        "symbol": symbol, "exchange": exchange, "company": financials.get("company") or instrument.get("name") or symbol,
        "price": market["price"], "change_pct": None, "technical": technical, "fundamental": financials,
        "fundamental_score": None, "trade_plan": None, "market_data": market, "position": position,
        "timeframes": timeframes, "candle_source": provider_name(), "verdict": action,
        "decision": {"action": action, "confidence": "LOW", "reasons": gaps, "risk_tolerance": getattr(req, "risk_tolerance", None),
                     "trend": "Bullish" if bullish else ("Bearish" if bearish else "Sideways"),
                     "reversal": reversal_checks(frame), "confirmed_signal": bool(signals.iloc[-1])},
        "strategy_filter": {"strategy": req.strategy, "name": NAMES[req.strategy], "minimum": req.min_win_rate,
                            "matched": False, "trades": history["out_of_sample"]["trades"] if history else 0,
                            "win_rate": history["out_of_sample"]["win_rate"] if history and history["verified"] else None,
                            "validation": history},
    }


def evaluate_stock(symbol, exchange, instrument, req, *, scanner=False):
    args = (symbol, exchange, instrument, req.capital, req.risk_pct, req.holding_days)
    if req.strategy is None:
        return analyze_one(*args)
    candles = candle_df(symbol, exchange, instrument)
    if req.strategy in NAMES:
        return strict_research(symbol, exchange, instrument, req, candles)
    technical = technical_analysis(candles)
    if scanner and req.strategy == "high" and technical["score"] < 75:
        return None
    history = simulate_backtest(candles, symbol, exchange, 365, req.capital)
    trades = history["trades"] if history else 0
    wins = history["winning_trades"] if history else 0
    qualified = bool(trades and wins * 100 >= req.min_win_rate * trades
                     and (req.strategy != "high" or technical["score"] >= 75))
    if scanner and not qualified:
        return None
    result = analyze_one(*args, technical=technical)
    result["strategy_filter"] = {
        "strategy": req.strategy, "minimum": req.min_win_rate, "matched": qualified,
        "trades": trades, "win_rate": history["win_rate"] if trades else None,
    }
    if not qualified and result["verdict"] == "BUY CANDIDATE":
        result["verdict"] = "WAIT / HOLD"
    return result


@app.post("/api/analyze")
def analyze(req:AnalyzeRequest):
    if req.holding and (req.quantity is None or req.average_price is None):
        raise HTTPException(422, "Enter the quantity and average purchase price for an existing holding.")
    symbol = req.symbol.strip().upper()
    exchanges = research_exchanges(req.exchange)
    universe = available_instruments()
    listings = [(exchange, universe[f"{exchange}:{symbol}"]) for exchange in exchanges
                if f"{exchange}:{symbol}" in universe]
    if not listings:
        raise HTTPException(400, f"{symbol} was not found in the selected market.")
    results = []
    errors = []
    for exchange, instrument in listings:
        try:
            results.append(evaluate_stock(symbol, exchange, instrument, req))
        except Exception as error:
            errors.append({"exchange": exchange, "error": str(error)})
    if not results:
        raise HTTPException(502, errors[0]["error"])
    results.sort(key=lambda item: (item.get("strategy_filter", {}).get("matched", True),
                                  item["technical"]["score"]), reverse=True)
    selected = dict(results[0])
    if len(exchanges) > 1:
        selected["listings"] = [
            {"exchange": item["exchange"], "technical_score": item["technical"]["score"],
             "strategy_filter": item.get("strategy_filter")} for item in results
        ]
        selected["listing_errors"] = errors
    return selected


@app.post("/api/portfolio/broker-holdings")
def broker_holdings():
    provider = provider_name()
    from_angel = market_provider.get() == "angel"
    try:
        if from_angel:
            rows = angel_one.holdings(angel_token.get())
        else:
            rows = upstox_get("https://api.upstox.com/v2/portfolio/long-term-holdings", timeout=10).get("data")
        if not isinstance(rows, list):
            raise ValueError("Unexpected holdings response")
    except (RuntimeError, OSError, ValueError) as error:
        expired = "expired" in str(error) or not (angel_token.get() if from_angel else read_access_token())
        message = f"Reconnect {provider} to load your holdings." if expired else f"{provider} holdings are temporarily unavailable."
        return JSONResponse({"detail": message}, status_code=401 if expired else 502,
                            headers={"Cache-Control": "no-store"})

    holdings = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = row.get("trading_symbol") or row.get("tradingsymbol")
        if not isinstance(symbol, str) or not symbol.strip():
            continue
        quantity = financial_number(row.get("quantity"))
        pending = financial_number(row.get("t1quantity" if from_angel else "t1_quantity"))
        if (quantity or 0) <= 0 and (pending or 0) <= 0:
            continue
        holdings.append({
            "symbol": symbol.strip().removesuffix("-EQ") if from_angel else symbol.strip(),
            "company": row.get("company_name"), "exchange": row.get("exchange"),
            "quantity": quantity, "pending_quantity": pending,
            "average_price": financial_number(row.get("averageprice" if from_angel else "average_price")),
            "last_price": financial_number(row.get("ltp" if from_angel else "last_price")),
            "pnl": financial_number(row.get("profitandloss" if from_angel else "pnl")),
        })
    holdings.sort(key=lambda holding: holding["symbol"])
    return JSONResponse({"holdings": holdings, "broker": provider,
                         "refreshed_at": datetime.datetime.now(ZoneInfo("Asia/Kolkata")).isoformat()},
                        headers={"Cache-Control": "no-store"})


@app.post("/api/portfolio/quotes")
def portfolio_quotes(req: PortfolioQuoteRequest):
    universe = available_instruments()
    if market_provider.get() == "angel":
        lookup = {}
        for listing in req.listings:
            instrument = universe.get(f"{listing.exchange}:{listing.symbol}")
            if instrument:
                token = angel_one.instrument_token(listing.exchange, listing.symbol, instrument)
                if token:
                    lookup[(listing.exchange, token)] = listing
        groups = {}
        for exchange, token in lookup:
            groups.setdefault(exchange, []).append(token)
        try:
            raw_quotes = angel_one.quotes(angel_token.get(), groups) if groups else []
        except angel_one.AngelError as error:
            raise HTTPException(401 if "session expired" in str(error) else 502, str(error)) from None
        results = []
        for quote in raw_quotes:
            listing = lookup.get((quote.get("exchange"), str(quote.get("symbolToken"))))
            price = financial_number(quote.get("ltp"))
            if listing and price is not None and price > 0:
                results.append({**listing.model_dump(), "price": price,
                    "time": angel_one.timestamp(quote.get("exchFeedTime")),
                    "trade_time": angel_one.timestamp(quote.get("exchTradeTime")), "source": provider_name()})
        return {"quotes": results}
    lookup = {}
    for listing in req.listings:
        instrument = universe.get(f"{listing.exchange}:{listing.symbol}")
        if instrument:
            lookup[instrument["instrument_key"]] = listing
    if not lookup:
        return {"quotes": []}
    try:
        payload = upstox_get("https://api.upstox.com/v3/market-quote/quotes",
                             {"instrument_key": ",".join(lookup)}, timeout=10)
    except (RuntimeError, OSError, ValueError) as error:
        code = 401 if "Upstox access token expired" in str(error) else 502
        raise HTTPException(code, "Upstox quotes unavailable. Check your connection and retry.") from error
    quotes = []
    for quote in (payload.get("data") or {}).values():
        listing = lookup.get(quote.get("instrument_token"))
        price = financial_number(quote.get("last_price"))
        if listing and price is not None and price > 0:
            quotes.append({**listing.model_dump(), "price": price, "time": quote.get("timestamp"),
                           "trade_time": quote.get("last_trade_time"), "source": "Upstox Full Market Quotes V3"})
    return {"quotes": quotes}


@app.post("/api/portfolio/events")
def company_events(listing: ListingRequest):
    instrument = resolve_instrument(listing.symbol, listing.exchange)
    if not instrument:
        raise HTTPException(404, "Listing not found in Upstox.")
    isin = instrument.get("isin") or instrument["instrument_key"].partition("|")[2]
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", isin):
        raise HTTPException(422, "Company events are unavailable for this instrument.")
    try:
        payload = upstox_get(f"https://api.upstox.com/v2/fundamentals/{isin}/corporate-actions", timeout=8)
        records = payload.get("data")
        if not isinstance(records, list):
            raise ValueError("Missing event data")
    except (RuntimeError, ValueError, OSError) as error:
        raise HTTPException(502, "Upstox corporate-action data unavailable.") from error
    today = datetime.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    events = []
    for item in records:
        name = item.get("name")
        try:
            date = datetime.datetime.strptime(item.get("expiry_date", ""), "%d %b %Y").date()
        except (ValueError, TypeError):
            continue
        if isinstance(name, str) and today - datetime.timedelta(days=90) <= date <= today + datetime.timedelta(days=90):
            events.append({"name": name, "date": date.isoformat(), "upcoming": date >= today})
    return {"events": sorted(events, key=lambda item: (item["date"], item["name"])),
            "source": "Upstox Corporate Actions", "checked_at": datetime.datetime.now(ZoneInfo("Asia/Kolkata")).isoformat()}


@app.post("/api/scan/evidence")
def scanner_evidence(req: EvidenceRequest):
    instrument = resolve_instrument(req.symbol, req.exchange)
    if not instrument:
        raise HTTPException(404, "Listing not found in Upstox.")
    today = datetime.datetime.now(ZoneInfo("Asia/Kolkata")).date()

    def closes(key):
        candles = candle_df(req.symbol, req.exchange, {"instrument_key": key}, timeout=8)
        completed = candles[candles.date.dt.date < today]
        return completed.set_index("date").close

    jobs = {"stock": lambda: closes(instrument["instrument_key"]), "nifty": lambda: closes("NSE_INDEX|Nifty 50"),
            "events": lambda: company_events(req)}
    if req.sector_index:
        jobs["sector"] = lambda: closes(f"NSE_INDEX|{req.sector_index}")

    def fetch(call):
        try:
            return call()
        except (HTTPException, RuntimeError, OSError, ValueError):
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {key: pool.submit(copy_context().run, fetch, call) for key, call in jobs.items()}
        data = {key: future.result() for key, future in futures.items()}
    relative = None
    if data["stock"] is not None and data["nifty"] is not None:
        aligned = pd.concat([data["stock"], data["nifty"]], axis=1, join="inner").dropna().tail(21)
        if len(aligned) == 21 and (aligned.iloc[0] > 0).all():
            stock, index = ((aligned.iloc[-1] / aligned.iloc[0] - 1) * 100).tolist()
            relative = {"stock": stock, "benchmark": index, "difference": stock - index,
                        "as_of": str(aligned.index[-1])[:10], "sessions": 20}
    sector = None
    if data.get("sector") is not None:
        closes20 = data["sector"].tail(20)
        if len(closes20) == 20 and closes20.iloc[-1] > 0:
            average = float(closes20.mean())
            sector = {"index": req.sector_index, "close": float(closes20.iloc[-1]), "sma20": average,
                      "direction": "Above 20-day average" if closes20.iloc[-1] > average else
                                   ("Below 20-day average" if closes20.iloc[-1] < average else "At 20-day average"),
                      "as_of": str(closes20.index[-1])[:10]}
    return {"relative": relative, "sector": sector, "events": data["events"], "source": provider_name() + " · historical candles; company events via Upstox",
            "full_scanner_verified": False}


def watchlist_signal(symbol, exchange, instrument, req):
    today = datetime.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    candles = candle_df(symbol, exchange, instrument, timeout=8)
    frame = prepare(candles[candles.date.dt.date < today])
    if len(frame) < 22:
        return {"symbol": symbol, "exchange": exchange, "error": "Insufficient completed daily candles."}
    signals = signal_mask(frame, req.strategy)
    triggered = bool(signals.iloc[-1])
    history = validation(frame, signals, req) if triggered else None
    latest = frame.iloc[-1]
    return {
        "symbol": symbol, "exchange": exchange, "company": instrument.get("name") or symbol,
        "close": financial_number(latest.close), "date": str(latest.date)[:10], "triggered": triggered,
        "verified": bool(history and history["verified"]), "passed": bool(history and history["passed"]),
        "trades": history["out_of_sample"]["trades"] if history else None,
        "win_rate": history["out_of_sample"]["win_rate"] if history and history["verified"] else None,
    }


@app.post("/api/scan/watchlist")
def scan_watchlist(req: WatchlistScanRequest):
    exchanges = research_exchanges(req.exchange)
    if req.strategy not in NAMES:
        raise HTTPException(422, "Select a dashboard strategy.")
    if req.horizon == "intraday":
        raise HTTPException(422, "Fast scan uses completed daily candles. Choose a daily-based horizon.")
    symbols = list(dict.fromkeys(symbol.strip().upper() for symbol in req.symbols))
    if any(not re.fullmatch(r"[A-Z0-9][A-Z0-9&._-]{0,23}", symbol) for symbol in symbols):
        raise HTTPException(422, "Enter valid exchange symbols separated by commas or spaces.")
    universe = available_instruments()
    listings = [(symbol, exchange, universe[f"{exchange}:{symbol}"])
                for symbol in symbols for exchange in exchanges if f"{exchange}:{symbol}" in universe]
    found = {symbol for symbol, _, _ in listings}

    def screen(symbol, exchange, instrument):
        try:
            return watchlist_signal(symbol, exchange, instrument, req)
        except (RuntimeError, ValueError, OSError) as error:
            if "access token expired" in str(error) or "session expired" in str(error):
                return {"symbol": symbol, "exchange": exchange, "expired": True}
            return {"symbol": symbol, "exchange": exchange, "error": f"{provider_name()} price history unavailable."}

    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(copy_context().run, screen, *listing) for listing in listings]
        results = [job.result() for job in jobs]
    if any(result.get("expired") for result in results):
        raise HTTPException(401, f"{provider_name()} session expired. Reconnect and run the scan again.")
    results.sort(key=lambda item: (not item.get("triggered", False), item["symbol"], item["exchange"]))
    return {"results": results, "not_found": [symbol for symbol in symbols if symbol not in found],
            "strategy_name": NAMES[req.strategy], "source": f"{provider_name()} historical daily candles"}


class ReversalScanRequest(BaseModel):
    offset: int = Field(default=0, ge=0, le=50)


@lru_cache(maxsize=1)
def nifty_constituents(day):
    import requests
    url = "https://archives.nseindia.com/content/indices/ind_nifty50list.csv"
    try:
        response = requests.get(url, timeout=8)
        response.raise_for_status()
        rows = list(csv.DictReader(response.text.splitlines()))
        listings = [(row.get("Symbol", "").strip(), row.get("Company Name", "").strip(), row.get("ISIN Code", "").strip()) for row in rows]
        if len(listings) != 50 or len({symbol for symbol, _, _ in listings}) != 50 or any(not symbol or not isin for symbol, _, isin in listings):
            raise ValueError("Unexpected constituent list")
    except (requests.RequestException, ValueError, TypeError):
        raise HTTPException(502, "The official Nifty 50 constituent list is unavailable. Try again shortly.") from None
    return tuple(sorted(listings))


@app.post("/api/scan/reversals")
def scan_reversals(req: ReversalScanRequest):
    today = datetime.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    listings = nifty_constituents(today)
    batch = listings[req.offset:req.offset + 5]
    source = provider_name()

    def screen(symbol, name, isin):
        try:
            candles = candle_df(symbol, "NSE", {"instrument_key": f"NSE_EQ|{isin}"}, timeout=8, days=130)
            frame = prepare(candles[candles.date.dt.date < today])
            if len(frame) < 51:
                return {"unavailable": True}
        except (RuntimeError, OSError, ValueError) as error:
            return {"expired": True} if "expired" in str(error) else {"unavailable": True}
        signals = bullish_reversal(frame).tail(3)
        latest = frame.iloc[-1]
        if not signals.any() or not (latest.close > latest.ema20 and latest.close > latest.sma50 and latest.macd > latest.signal):
            return {}
        signal = frame.loc[signals[signals].index[-1]]
        return {"match": {"symbol": symbol, "company": name, "exchange": "NSE",
                          "signal_date": str(signal.date)[:10], "close_date": str(latest.date)[:10],
                          "close": float(latest.close), "rsi": float(signal.rsi),
                          "volume_multiple": float(signal.volume / signal.volume_average)}}

    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(copy_context().run, screen, *listing) for listing in batch]
        results = [job.result() for job in jobs]
    if any(result.get("expired") for result in results):
        raise HTTPException(401, f"Reconnect {source} to continue the reversal scan.")
    stop = req.offset + len(batch)
    return {"matches": [result["match"] for result in results if "match" in result],
            "checked": len(batch), "unavailable": sum(bool(result.get("unavailable")) for result in results),
            "total": len(listings), "next_offset": stop if stop < len(listings) else None,
            "source": source}


@app.post("/api/scan")
def scan(req:ScanRequest):
    ex = req.exchange.upper()
    exchanges = research_exchanges(ex)
    if req.strategy in NAMES:
        # The strict scanner requires an automated evidence source for these mandatory gates.
        return {"exchange": ex, "next_offset": None, "universe_checked": 0, "successful": 0,
                "filtered": 0, "failed": 0, "top10": [], "blocked": True,
                "note": "Scanner paused: verified company events, sector trend and benchmark-relative strength are not available to the automatic scanner."}
    universe = available_instruments()
    items = [(exchange, symbol, instrument) for key, instrument in universe.items()
             for exchange, symbol in [key.split(":", 1)]
             if exchange in exchanges and instrument.get("tradingsymbol")]
    if not items: raise HTTPException(400,"No Upstox instruments configured. Use Refresh instruments first.")
    next_offset = None
    if HOSTED:
        items.sort()
        offset = max(0, req.offset)
        stop = offset + 5
        next_offset = stop if stop < len(items) else None
        items = items[offset:stop]
    results=[]; errors=[]; filtered=0
    # Conservative serial requests; respect broker rate limits and avoid bursts.
    for exchange,sym,inst in items:
        try:
            a=evaluate_stock(sym,exchange,inst,req,scanner=True)
            if a is None:
                filtered += 1
                continue
            ta=a["technical"]
            # Score ranks momentum/trend/liquidity; fundamentals are displayed but unavailable data is not fabricated.
            if ta["avg_volume_20d"] and ta["avg_volume_20d"]>0:
                volratio=ta["volume"]/ta["avg_volume_20d"]
            else: volratio=0
            rank=0.70*ta["score"]+min(15,volratio*5)+ (5 if ta["rsi"] is not None and 50<=ta["rsi"]<=68 else 0)
            a["scanner_score"]=round(rank,1)
            a["scanner_status"]="BUY CANDIDATE" if a["verdict"]=="BUY CANDIDATE" else ("WATCH" if ta["score"]>=60 else "SKIP")
            results.append(a)
        except Exception as e:
            if HOSTED and "Upstox access token expired" in str(e):
                raise HTTPException(401, str(e)) from e
            errors.append({"symbol":sym,"exchange":exchange,"error":str(e)})
        finally:
            time.sleep(0.15)
    results.sort(key=lambda x:x["scanner_score"],reverse=True)
    return {"exchange":ex,"generated_at":datetime.datetime.now().astimezone().isoformat(),
      "next_offset":next_offset, "universe_checked":len(items),"successful":len(results)+filtered,"filtered":filtered,"failed":len(errors),
      "top10":results[:max(1,min(req.limit,10))],"errors":errors[:20],
      "method":"Technical momentum, trend and relative volume ranking. Fundamentals shown separately where licensed data is available.",
      "note":"Scanner results are candidates for manual review, not automatic buy instructions. No orders are placed."}


def run_backtest(symbol, exchange, inst, lookback_days, initial_capital):
    """Conservative daily-bar EMA crossover test; entry next session, stop checked before target."""
    result = simulate_backtest(candle_df(symbol,exchange,inst), symbol, exchange, lookback_days, initial_capital)
    if result is None:
        raise RuntimeError("Not enough daily candles for a meaningful backtest (need at least 80).")
    return result


def simulate_backtest(candles, symbol, exchange, lookback_days, initial_capital):
    df = candles.copy()
    cutoff=pd.Timestamp.now(tz=None)-pd.Timedelta(days=max(180,min(int(lookback_days),1800)))
    df=df[df["date"]>=cutoff].reset_index(drop=True)
    if len(df)<80:
        return None
    df["ema9"]=df.close.ewm(span=9,adjust=False).mean()
    df["ema21"]=df.close.ewm(span=21,adjust=False).mean()
    df["sma50"]=df.close.rolling(50).mean()
    tr=pd.concat([df.high-df.low,(df.high-df.close.shift()).abs(),(df.low-df.close.shift()).abs()],axis=1).max(axis=1)
    df["atr"]=tr.ewm(alpha=1/14,adjust=False).mean()
    trades=[]; cash=float(initial_capital); equity=[cash]; position=None
    for i in range(51,len(df)):
        row=df.iloc[i]; prev=df.iloc[i-1]
        if position:
            exit_price=None; reason=None
            if row.low<=position["stop"]:
                exit_price=position["stop"]; reason="Stop loss"
            elif row.high>=position["target"]:
                exit_price=position["target"]; reason="Target"
            elif i==len(df)-1:
                exit_price=float(row.close); reason="End of test"
            if exit_price is not None:
                pnl=(exit_price-position["entry"])*position["qty"]
                cash+=pnl
                trades.append({k:v for k,v in position.items() if k!="entry_index"}|{"exit_date":str(row.date)[:10],"exit":round(exit_price,2),
                    "pnl":round(pnl,2),"return_pct":round(pnl/(position["entry"]*position["qty"])*100,2),"exit_reason":reason})
                position=None
        if i + 1 < len(df) and position is None and prev.ema9<=prev.ema21 and row.ema9>row.ema21 and row.close>row.sma50 and pd.notna(row.atr):
            entry_i=i+1; entry=float(df.iloc[entry_i].open)
            stop=max(entry-2*float(row.atr),entry*.93); risk=entry-stop
            if risk>0 and cash>0:
                qty=min(math.floor((cash*.01)/risk),math.floor(cash/entry))
                if qty>0:
                    position={"entry_date":str(df.iloc[entry_i].date)[:10],"entry_index":entry_i,"entry":round(entry,2),
                        "stop":round(stop,2),"target":round(entry+2*risk,2),"qty":int(qty)}
        mtm=cash+((float(row.close)-position["entry"])*position["qty"] if position and i>=position.get("entry_index",i) else 0)
        equity.append(mtm)
    if position:
        last=df.iloc[-1]; exit_price=float(last.close); pnl=(exit_price-position["entry"])*position["qty"]
        cash+=pnl
        trades.append({k:v for k,v in position.items() if k!="entry_index"}|{"exit_date":str(last.date)[:10],"exit":round(exit_price,2),"pnl":round(pnl,2),
            "return_pct":round(pnl/(position["entry"]*position["qty"])*100,2),"exit_reason":"End of test"})
    wins=[t for t in trades if t["pnl"]>0]; losses=[t for t in trades if t["pnl"]<0]
    gp=sum(t["pnl"] for t in wins); gl=abs(sum(t["pnl"] for t in losses))
    peak=initial_capital; max_dd=0
    for value in equity:
        peak=max(peak,value); max_dd=max(max_dd,(peak-value)/peak*100 if peak else 0)
    return {"symbol":symbol,"exchange":exchange,"period_start":str(df.iloc[0].date)[:10],"period_end":str(df.iloc[-1].date)[:10],
        "initial_capital":round(initial_capital,2),"ending_capital":round(cash,2),"net_pnl":round(cash-initial_capital,2),
        "return_pct":round((cash/initial_capital-1)*100,2) if initial_capital else 0,"trades":len(trades),
        "winning_trades":len(wins), "win_rate":round(len(wins)/len(trades)*100,1) if trades else 0,
        "profit_factor":round(gp/gl,2) if gl else (None if not gp else "∞"),"max_drawdown_pct":round(max_dd,2),
        "trade_log":trades[-30:],"method":"Daily EMA 9/21 bullish crossover above SMA50; next-session open entry; 2x ATR stop and 2R target; stop assumed first if both levels trade within one daily candle. Brokerage, taxes, slippage and corporate-action adjustments are not modelled."}

@app.post("/api/backtest")
def backtest(req:BacktestRequest):
    s=req.symbol.strip().upper(); ex=req.exchange.upper()
    if req.initial_capital<=0: raise HTTPException(400,"Initial capital must be greater than zero.")
    inst=resolve_instrument(s,ex)
    if not inst: raise HTTPException(400,f"{ex}:{s} not found in instruments.json.")
    if req.strategy in NAMES:
        try:
            candles = candle_df(s, ex, inst)
            today = datetime.datetime.now(ZoneInfo("Asia/Kolkata")).date()
            cutoff = pd.Timestamp(today) - pd.Timedelta(days=max(365, min(req.lookback_days, 1900)))
            prepared = prepare(candles[candles.date.dt.date < today])
            history = validation(prepared, signal_mask(prepared, req.strategy), req, requested_start=cutoff)
        except Exception as error:
            raise HTTPException(502, str(error)) from error
        return {"strategy_name": NAMES[req.strategy], "validation": history, "source": provider_name()}
    try: return run_backtest(s,ex,inst,req.lookback_days,req.initial_capital)
    except Exception as e: raise HTTPException(502,str(e))


class AdvancedScanRequest(BaseModel):
    offset: int = Field(default=0, ge=0)
    market: Literal["NSE", "BSE", "BOTH"] = "NSE"
    min_turnover: float = Field(default=5_000_000, ge=0, le=1e12)
    min_price: float = Field(default=20, ge=0, le=1e6)
    min_candles: int = Field(default=120, ge=60, le=252)


class ScannerResearchRequest(ListingRequest):
    min_turnover: float = Field(default=5_000_000, ge=0, le=1e12)
    min_price: float = Field(default=20, ge=0, le=1e6)
    capital: float = Field(default=100_000, ge=1, le=1e9)
    risk_percent: float = Field(default=1, gt=0, le=5)
    cost_bps: float = Field(default=25, ge=0, le=500)



class AdvancedBacktestRequest(BaseModel):
    offset: int = Field(default=0, ge=0)
    strategy: str = "all"
    universe: Literal["single", "watchlist", "scanner", "all", "nifty50", "nifty500"] = "single"
    listings: list[ListingRequest] = Field(default_factory=list, max_length=100)
    market: Literal["NSE", "BSE", "BOTH"] = "BOTH"
    years: Literal[0, 1, 2, 3, 5] = 5
    timeframe: Literal["daily", "weekly"] = "daily"
    trail_atr: float | None = Field(default=None, gt=0, le=20)
    capital: float = Field(default=100_000, ge=1, le=1e9)
    cost_bps: float | None = Field(default=None, ge=0, le=500)
    risk_percent: Literal[0.5, 1, 1.5, 2] = 1
    stop_percent: float | None = Field(default=None, gt=0, lt=100)
    atr_multiplier: float = Field(default=2, gt=0, le=20)
    reward_risk: float = Field(default=2, ge=.1, le=20)
    holding_days: int = Field(default=15, ge=1, le=252)
    max_positions: int = Field(default=1, ge=1, le=10)
    max_drawdown: float = Field(default=15, gt=0, le=100)


ADVANCED_CANDLES = OrderedDict()
ADVANCED_CANDLES_LOCK = Lock()


def today_in_india():
    return datetime.datetime.now(ZoneInfo("Asia/Kolkata")).date()


def cached_candles(symbol, exchange, instrument, days, end_date=None):
    token = angel_token.get() if market_provider.get() == "angel" else read_access_token()
    india_now = datetime.datetime.now(ZoneInfo("Asia/Kolkata"))
    cutoff = india_now.date() + datetime.timedelta(days=int(india_now.hour >= 18))
    key = (provider_name(), hash(token), instrument["instrument_key"], days, end_date, cutoff)
    now = time.monotonic()
    with ADVANCED_CANDLES_LOCK:
        cached = ADVANCED_CANDLES.get(key)
        if cached and now - cached[0] < 900:
            ADVANCED_CANDLES.move_to_end(key)
            return cached[1]
    frame = candle_df(symbol, exchange, instrument, timeout=12, days=days, end_date=end_date)
    frame = frame[(frame.date.dt.date < cutoff) & (frame.close > 0)
                  & (frame.open > 0) & (frame.low > 0) & (frame.high >= frame.low) & (frame.volume >= 0)]
    with ADVANCED_CANDLES_LOCK:
        ADVANCED_CANDLES[key] = (now, frame)
        ADVANCED_CANDLES.move_to_end(key)
        if len(ADVANCED_CANDLES) > 128:
            ADVANCED_CANDLES.popitem(last=False)
    return frame


@lru_cache(maxsize=64)
def swing_constituents(slug, india_day):
    import requests
    url = f"https://archives.nseindia.com/content/indices/ind_{slug}list.csv"
    response = requests.get(url, timeout=8)
    response.raise_for_status()
    rows = tuple((row["Symbol"].strip(), row["Company Name"].strip(), row["ISIN Code"].strip())
                 for row in csv.DictReader(response.text.splitlines()))
    if not rows or len({row[0] for row in rows}) != len(rows):
        raise ValueError("Invalid NSE constituent list")
    return rows


class SwingScreenRequest(BaseModel):
    sector: str = Field(default="", max_length=40)
    offset: int = Field(default=0, ge=0)
    as_of: datetime.date | None = None


def swing_benchmark():
    name = "Nifty 50"
    return cached_candles(name, "NSE", {"instrument_key": f"NSE_INDEX|{name}"}, 460)


@app.post("/api/scan/swing")
def swing_screen(req: SwingScreenRequest):
    slug = swing_screener.SECTOR_FILES.get(req.sector) if req.sector else "nifty500"
    if not slug:
        raise HTTPException(422, "Official constituents are unavailable for this sector.")
    today = today_in_india()
    try:
        benchmark = swing_benchmark()
        if len(benchmark) < 22 or (today - benchmark.date.iloc[-1].date()).days > 5:
            raise ValueError("Completed benchmark history unavailable")
        as_of = benchmark.date.iloc[-1].date()
        listings = swing_constituents(slug, today)
    except verification.SOURCE_ERRORS:
        raise HTTPException(502, "NSE constituent list or recent benchmark history is unavailable.") from None
    if req.as_of is not None and req.as_of != as_of:
        raise HTTPException(409, "The market session changed. Start a new scan.")

    def inspect_listing(symbol, company, isin):
        try:
            candles = cached_candles(symbol, "NSE", {"instrument_key": f"NSE_EQ|{isin}"}, 460)
            metrics = swing_screener.inspect(candles, benchmark)
        except verification.SOURCE_ERRORS:
            return None
        return {"symbol": symbol, "company": company, **metrics,
                "chart": candles.close.tail(40).tolist()} if metrics is not None else None

    angel = market_provider.get() == "angel"
    batch = listings[req.offset:req.offset + (6 if angel else 16)]
    checked = parallel_market(inspect_listing, batch, max_workers=2 if angel else 4)
    results = [row for row in checked if row is not None]
    next_offset = req.offset + len(batch)
    return {"as_of": as_of, "source": provider_name(), "results": results, "total": len(listings),
            "checked": len(batch), "unavailable": len(batch) - len(results),
            "next_offset": next_offset if next_offset < len(listings) else None}


@app.post("/api/scan/sectors")
def sector_overview():
    def load_index(name):
        return cached_candles(name, "NSE", {"instrument_key": f"NSE_INDEX|{name}"}, 460)

    try:
        benchmark = swing_benchmark()
        market = sector_dashboard.index_metrics(benchmark)
        if market is None or (today_in_india() - benchmark.date.iloc[-1].date()).days > 5:
            raise ValueError("Nifty 50 history is incomplete or stale")
    except verification.SOURCE_ERRORS:
        raise HTTPException(502, "Recent completed Nifty 50 history is unavailable.") from None

    def sector_row(label, name):
        row = {"sector": label, "index": name, "screenable": label in swing_screener.SECTOR_FILES}
        if name is None:
            return {**row, "issue": "Sector benchmark unavailable"}
        try:
            metrics = sector_dashboard.index_metrics(load_index(name), benchmark)
        except verification.SOURCE_ERRORS:
            metrics = None
        return ({**row, **metrics} if metrics is not None else
                {**row, "issue": "Insufficient or unmatched completed sessions"})

    rows = parallel_market(sector_row, sector_dashboard.INDICES.items(), max_workers=3)
    rows.sort(key=lambda row: (
        -row.get("index_score", -1), -row.get("relative_21_pp", float("-inf")), row["sector"]
    ))
    breadth = None
    try:
        members = swing_constituents("nifty50", today_in_india())
        prices = nse_delivery_session(benchmark.date.iloc[-1].date())
        changes = [prices.get(symbol, (None, None, None))[2] for symbol, _, _ in members]
        if len(members) == 50 and all(change is not None for change in changes):
            breadth = {"advancing": sum(change > 0 for change in changes),
                       "declining": sum(change < 0 for change in changes),
                       "unchanged": sum(change == 0 for change in changes)}
    except verification.SOURCE_ERRORS:
        pass
    return {"source": provider_name() + " · completed NSE daily candles", "market": market, "breadth": breadth,
            "sectors": rows, "generated_at": datetime.datetime.now(ZoneInfo("Asia/Kolkata")).isoformat()}


def cash_universe(market):
    exchanges = research_exchanges(market)
    return [(exchange, symbol, instrument) for key, instrument in sorted(available_instruments().items())
            for exchange, symbol in [key.split(":", 1)] if exchange in exchanges]


def parallel_market(function, listings, *, max_workers=3):
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        workers = [pool.submit(copy_context().run, function, *listing) for listing in listings]
        return [worker.result() for worker in workers]


@lru_cache(maxsize=2)
def scanner_universe(india_day):
    try:
        return verification.load_cash_listings()
    except verification.SOURCE_ERRORS as error:
        raise HTTPException(502, f"Scanner instrument master unavailable: {error}") from error


@lru_cache(maxsize=12_000)
def screen_listing(provider, session_key, india_day, completed_today, key, exchange, symbol, name, price, turnover, history):
    instrument = {"instrument_key": key}
    try:
        candles = cached_candles(symbol, exchange, instrument, 720)
    except (RuntimeError, OSError, ValueError) as error:
        message = str(error)
        if "429" in message or "rate limit" in message.lower() or "too many requests" in message.lower():
            raise HTTPException(429, f"{provider} rate limit reached. Wait before resuming the scan.") from error
        if "expired" in message or "not connected" in message:
            raise HTTPException(401, f"Reconnect {provider} to continue.") from error
        raise
    if len(candles) < max(history, 200) or (india_day - candles.date.iloc[-1].date()).days > 7:
        return {"unavailable": True}
    # Apply listing filters before structural analysis.
    recent = candles.tail(20)
    if recent.close.iloc[-1] < price or (recent.close * recent.volume).median() < turnover:
        return {}
    bars = prepare(candles.tail(252))
    structure = scanner_research.price_structure(bars, financial_number)
    structure.update(close=float(bars.close.iloc[-1]), above_ema20=bool(bars.close.iloc[-1] > bars.ema20.iloc[-1]))
    phase = scanner_research.stage(structure, {})
    if phase in (None, "FAILED"):
        return {}
    return {"result":{"symbol":symbol,"exchange":exchange,"company":name,"stage":phase}}


@app.post("/api/scan/advanced")
def advanced_scan(req: AdvancedScanRequest):
    exchanges = research_exchanges(req.market)
    now = datetime.datetime.now(ZoneInfo("Asia/Kolkata"))
    source = provider_name()
    use_angel = market_provider.get() == "angel"
    token = angel_token.get() if use_angel else read_access_token()
    if not use_angel and not token:
        raise HTTPException(401, "Reconnect Upstox to continue.")
    universe = [(exchange, symbol, item) for (exchange, symbol), item in scanner_universe(now.date()).items()
                if exchange in exchanges]
    if not universe:
        raise HTTPException(503, "Scanner instrument master contains no eligible listings for this market.")
    # Group A BSE stocks and main NSE shares are screened first. Remaining listings still get screened.
    universe.sort(key=lambda listing: listing[2].get("group") not in {"A", "EQ"})
    batch = universe[req.offset:req.offset + (8 if use_angel else 24)]

    def evaluate(exchange, symbol, instrument):
        try:
            return screen_listing(source, hash(token), now.date(), now.hour >= 18, instrument["instrument_key"],
                                  exchange, symbol, instrument.get("name") or symbol,
                                  req.min_price, req.min_turnover, req.min_candles)
        except (RuntimeError, OSError, ValueError):
            return {"unavailable": True}

    result = parallel_market(evaluate, batch, max_workers=3 if use_angel else 8)
    next_offset = req.offset + len(batch)
    setup_issues = []
    if not read_access_token():
        setup_issues.append("Connect Upstox for company financial statements.")
    if not os.getenv("OPENAI_API_KEY", "").strip():
        setup_issues.append("OPENAI_API_KEY is missing on the server.")
    if not os.getenv("SCANNER_NEWS_URL", "").strip():
        setup_issues.append("SCANNER_NEWS_URL is missing. Full 90-day media, investor-relations and regulator coverage is unavailable.")
    if not os.getenv("SCANNER_FILINGS_URL", "").strip():
        setup_issues.append("SCANNER_FILINGS_URL is missing. Required governance and supplemental financial filings cannot be verified.")
    return {"results": [row["result"] for row in result if row.get("result")],
            "setup_issues": setup_issues,
            "checked": len(batch), "total": len(universe), "unavailable": sum(bool(row.get("unavailable")) for row in result),
            "next_offset": next_offset if next_offset < len(universe) else None, "source": source}


@lru_cache(maxsize=32)
def nse_delivery_session(day):
    import requests
    url = f"https://archives.nseindia.com/products/content/sec_bhavdata_full_{day:%d%m%Y}.csv"
    try:
        response = requests.get(url, headers={"User-Agent":"Mozilla/5.0"}, timeout=4)
        if response.status_code == 404:
            return {}
        response.raise_for_status()
        reader = csv.DictReader(response.text.splitlines(), skipinitialspace=True)
        if not {"SYMBOL","SERIES","DELIV_QTY","DELIV_PER"}.issubset(reader.fieldnames or ()):
            return {}
        def change(row):
            close = financial_number(row.get("CLOSE_PRICE"))
            previous = financial_number(row.get("PREV_CLOSE"))
            return close - previous if close is not None and previous is not None else None
        return {row["SYMBOL"].strip():(financial_number(row["DELIV_QTY"]),financial_number(row["DELIV_PER"]),change(row))
                for row in reader if row["SERIES"].strip() == "EQ"}
    except (requests.RequestException, ValueError, TypeError):
        return {}


def scanner_delivery(symbol):
    now = datetime.datetime.now(ZoneInfo("Asia/Kolkata"))
    end = now.date() if now.hour >= 18 else now.date() - datetime.timedelta(days=1)
    days = [end - datetime.timedelta(days=i) for i in range(16) if (end-datetime.timedelta(days=i)).weekday() < 5]
    records = parallel_market(lambda day: (day,nse_delivery_session(day).get(symbol)), [(day,) for day in days])
    samples = [(day,row) for day,row in records if row and row[0] is not None][:10]
    if not samples:
        return None
    latest, row = samples[0]
    past = sum(item[0] for _,item in samples[5:10])
    growth = (sum(item[0] for _,item in samples[:5]) / past - 1) * 100 if len(samples) == 10 and past > 0 else None
    return {"date":latest.isoformat(),"percentage":row[1],"five_session_growth":growth,
            "source":"NSE security-wise delivery files"}


@app.post("/api/scan/advanced/detail")
def advanced_scan_detail(req: ScannerResearchRequest):
    universe = scanner_universe(today_in_india())
    instrument = universe.get((req.exchange, req.symbol))
    if not instrument:
        raise HTTPException(404, "Listing not found.")
    now = datetime.datetime.now(ZoneInfo("Asia/Kolkata"))
    today = now.date()
    source = f"{provider_name()} historical candles"
    scanner_upstox = verification.upstox_request(upstox_headers)
    instrument_key = instrument["instrument_key"]
    listing = {"symbol": req.symbol.upper(), "exchange": req.exchange.upper(),
               "isin": instrument.get("isin") or instrument_key.partition("|")[2]}

    def technical():
        from urllib.parse import quote
        problems = []
        daily = weekly = None
        try:
            daily = cached_candles(req.symbol, req.exchange, instrument, 720)
        except verification.SOURCE_ERRORS as error:
            problems.append(verification.issue("daily.candles", source, error, "error"))
        # End at the last finished Friday, including Friday after the EOD cutoff.
        friday = today - datetime.timedelta(days=(today.weekday() - 4) % 7)
        if friday == today and now.hour < 18:
            friday -= datetime.timedelta(days=7)
        try:
            if market_provider.get() == "angel":
                history = cached_candles(req.symbol, req.exchange, instrument, 1900, friday)
                history = history[history.date.dt.date <= friday]
                weekly = history.groupby(history.date.dt.to_period("W-FRI")).agg(
                    {"date":"last","open":"first","high":"max","low":"min","close":"last","volume":"sum"}
                ).reset_index(drop=True).iloc[1:]
            else:
                start = friday - datetime.timedelta(days=1900)
                key = quote(instrument_key, safe="")
                endpoint = f"https://api.upstox.com/v3/historical-candle/{key}/weeks/1/{friday}/{start}"
                rows = scanner_upstox(endpoint, timeout=12)["data"]["candles"]
                weekly = pd.DataFrame(rows, columns=["date","open","high","low","close","volume","oi"])
                weekly["date"] = pd.to_datetime(weekly.date, utc=True).dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
                for col in ("open", "high", "low", "close", "volume"):
                    weekly[col] = pd.to_numeric(weekly[col], errors="coerce")
                weekly = weekly.dropna().sort_values("date").drop_duplicates("date")
                weekly = weekly[(weekly.date.dt.to_period("W-FRI").dt.end_time.dt.date <= friday)
                                & (weekly.low > 0) & (weekly.high >= weekly.low) & (weekly.volume >= 0)
                                & weekly.open.between(weekly.low, weekly.high) & weekly.close.between(weekly.low, weekly.high)]
        except verification.SOURCE_ERRORS as error:
            problems.append(verification.issue("weekly.candles", source, error, "error"))
        result = verification.technical(daily, weekly, source, today, financial_number)
        result["issues"].extend(problems)
        return result

    def latest_quote():
        if market_provider.get() == "angel":
            return market_snapshot(req.exchange, instrument, None, req.symbol)
        payload = scanner_upstox("https://api.upstox.com/v3/market-quote/quotes",
                             {"instrument_key": instrument_key}, timeout=8)
        row = next((row for row in payload["data"].values() if row.get("instrument_token") == instrument_key), {})
        return {"ltp": financial_number(row.get("last_price")), "last_trade_time": row.get("last_trade_time"),
                "quote_time": row.get("timestamp"), "previous_close": financial_number(row.get("prev_close_price")),
                "source": "Upstox Full Market Quotes V3"}

    nse_symbol = req.symbol.upper() if listing["exchange"] == "NSE" else next(
        (symbol for (exchange, symbol), item in universe.items()
         if exchange == "NSE" and item["isin"] == listing["isin"]), None)

    bse_instrument = instrument if listing["exchange"] == "BSE" else next(
        (item for (exchange, _), item in universe.items()
         if exchange == "BSE" and item["isin"] == listing["isin"]), {})
    bse_code = bse_instrument.get("exchange_token")
    tasks = {
        "technical": technical,
        "fundamental": lambda: verification.fundamentals({**listing, "nse_symbol": nse_symbol}, scanner_upstox, financial_number, today),
        "news": lambda: verification.news({**listing, "nse_symbol": nse_symbol, "bse_code": bse_code}, scanner_upstox, today),
        "quote": latest_quote,
        "nse_delivery": lambda: scanner_delivery(nse_symbol) if nse_symbol else None,
    }

    def collect(name, task):
        try:
            return task()
        except verification.SOURCE_ERRORS as error:
            return {"evidence": {}, "issues": [verification.issue(name, provider_name(), error, "error")]}

    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {name: pool.submit(copy_context().run, collect, name, task) for name, task in tasks.items()}
        checks = {name: job.result() for name, job in jobs.items()}
    delivery = checks.pop("nse_delivery")
    market = {"market_up": None, "sector_up": None, "issues": []}
    sector = checks["fundamental"].get("sector")
    try:
        defaults = {"refineries": "Nifty Oil & Gas", "banks": "Nifty Bank", "private sector bank": "Nifty Bank",
                    "public sector bank": "Nifty PSU Bank", "it - software": "Nifty IT",
                    "pharmaceuticals": "Nifty Pharma", "automobile": "Nifty Auto", "metals": "Nifty Metal"}
        configured = json.loads(os.getenv("SCANNER_SECTOR_INDICES", "{}"))
        index_by_sector = defaults | {name.casefold(): index for name, index in configured.items()}
        sector_index = index_by_sector.get(sector.casefold()) if isinstance(sector, str) else None
    except (ValueError, AttributeError):
        sector_index = None
        market["issues"].append(verification.issue("sector_index", "Scanner configuration", "SCANNER_SECTOR_INDICES must be a JSON object", "error"))
    daily = checks["technical"]["evidence"].get("daily", {})
    stock_closes = daily.get("relative_closes", {})
    for field, index in (("nifty", "Nifty 50"), ("sector", sector_index)):
        if not index:
            market["issues"].append(verification.issue(field, source, f"No configured benchmark for sector {sector or 'unknown'}"))
            continue
        segment = "BSE_INDEX" if index == "SENSEX" else "NSE_INDEX"
        try:
            if not isinstance(index, str) or not re.fullmatch(r"[A-Za-z0-9 &._-]{1,60}", index):
                raise ValueError("Configured benchmark is not an index name")
            closes = cached_candles(index, segment[:3], {"instrument_key": f"{segment}|{index}"}, 75).tail(32)
            if len(closes) < 21 or (today - closes.date.iloc[-1].date()).days > 7:
                raise ValueError("Insufficient recent completed benchmark candles")
            bench = {str(row.date.date()):float(row.close) for row in closes.itertuples()}
            relative = scanner_research.relative_strength(stock_closes, bench)
            market.update({f"{field}_index": index, f"{field}_as_of": str(closes.date.iloc[-1].date()),
                           f"{field}_relative_pp":relative})
            if relative is None:
                market["issues"].append(verification.issue(field, source, "21 matched closing sessions are unavailable"))
        except verification.SOURCE_ERRORS as error:
            market["issues"].append(verification.issue(field, f"{source} / {index}", error))
    quote = checks.pop("quote")
    quote_issues = list(quote.pop("issues", []))
    for field in ("ltp", "last_trade_time"):
        if quote.get(field) is None:
            quote_issues.append(verification.issue(field, provider_name(), "Listing quote field missing"))
    stamp = quote.get("last_trade_time")
    quote["price_kind"] = "Last broker trade · feed latency unknown"
    quote["usable_for_entry"] = False
    if stamp is not None:
        try:
            quote_time = (datetime.datetime.fromtimestamp(int(stamp) / 1000, datetime.timezone.utc)
                          if str(stamp).isdigit() else datetime.datetime.fromisoformat(stamp))
            if quote_time.tzinfo is None:
                raise ValueError("Trade time has no timezone")
            quote["last_trade_time"] = quote_time.isoformat()
            if (now - quote_time).days > 7:
                quote_issues.append(verification.issue("last_trade_time", quote.get("source"), f"Last trade was {quote_time.isoformat()}", "stale"))
            elif (quote_time - now).total_seconds() > 300:
                raise ValueError("Trade timestamp is in the future")
            age = (now - quote_time).total_seconds()
            if 0 <= age <= 120:
                quote["usable_for_entry"] = True
                quote["price_kind"] = "Recent broker trade"
            elif (daily.get("as_of") == str(quote_time.astimezone(now.tzinfo).date())
                  and daily.get("close") and quote.get("ltp") == daily["close"]):
                quote["usable_for_entry"] = True
                quote["price_kind"] = "Verified completed close · entry conditional on next session"
            elif age > 120:
                quote["price_kind"] = "Older broker trade · live entry unavailable"
        except verification.SOURCE_ERRORS as error:
            quote_issues.append(verification.issue("last_trade_time", quote.get("source"), error, "error"))
    ltp = quote.get("ltp")
    if ltp is not None and ltp > 0:
        quote["change_pct"] = scanner_research.ratio_change(ltp, quote.get("previous_close"))
    elif daily.get("close"):
        quote.update({"ltp":daily["close"],"last_trade_time":daily.get("as_of"),
                      "price_kind":"Completed daily close · quote unavailable","source":source,
                      "change_pct":scanner_research.ratio_change(daily["close"],daily.get("previous_close"))})
    checks["ai"] = verification.ai_review({**listing,"company":instrument.get("name")}, checks, market, quote)
    score = scanner_research.quality(checks, market)
    overall = verification.status(checks | {"quote":{"evidence":ltp,"issues":quote_issues},
                                           "benchmarks":{"evidence":market.get("nifty_relative_pp") is not None
                                                       and market.get("sector_relative_pp") is not None,"issues":market["issues"]}})
    labels = {verification.VERIFIED:"FULLY VERIFIED – Technical, fundamental and material news checks completed.",
              verification.PARTIAL:"PARTIALLY VERIFIED – Some required information unavailable.",
              verification.MISSING:"NOT VERIFIED – Insufficient evidence to make a reliable recommendation.",
              verification.STALE:"NOT VERIFIED – Required evidence is outdated.",
              verification.FAILED:"VERIFICATION FAILED – Data retrieval or AI processing error."}
    report = {**listing, "quote":quote,"quote_issues":quote_issues,"checks":checks,"scores":score,"market":market,
              "checked_at":now.isoformat(),"qualification":labels[overall],"fully_verified":overall == verification.VERIFIED}
    fundamental_verified = verification.status({"fundamental":checks["fundamental"]}) == verification.VERIFIED
    technical_verified = verification.status({"technical":checks["technical"]}) == verification.VERIFIED
    relative_values = [market.get("nifty_relative_pp"), market.get("sector_relative_pp")]
    report["evidence_scorecard"] = {
        "fundamental_100": round(score["fundamental"] * 100 / 30, 2) if fundamental_verified else None,
        "fundamental_25": round(score["fundamental"] * 25 / 30, 2) if fundamental_verified else None,
        "technical_25": round(score["technical"] * 25 / 35, 2) if technical_verified else None,
        "momentum_20": 10 * sum(value > 0 for value in relative_values) if all(value is not None for value in relative_values) else None,
        "volume_institutional_10": None, "valuation_10": None, "risk_liquidity_10": None, "overall_100": None,
    }
    report["exchange_delivery"] = delivery if delivery and "date" in delivery else None
    report["recommendation"] = scanner_research.decide(report, req)
    try:
        verification.store_report(report, provider_name())
    except (OSError, verification.sqlite3.Error) as error:
        checks["ai"]["issues"].append(verification.issue("report_storage", "Scanner report database", error, "error"))
        report["qualification"] = labels[verification.FAILED]
        report["fully_verified"] = False
        report["recommendation"] = scanner_research.decide(report, req)
    return report


@lru_cache(maxsize=1)
def nifty500_constituents(day):
    import requests
    try:
        response = requests.get("https://archives.nseindia.com/content/indices/ind_nifty500list.csv", timeout=8)
        response.raise_for_status()
        rows = tuple((row["Symbol"], row["Company Name"], row["ISIN Code"]) for row in csv.DictReader(response.text.splitlines()))
        if len(rows) < 450 or len({row[0] for row in rows}) != len(rows):
            raise ValueError("Unexpected constituent list")
        return tuple(sorted(rows))
    except (requests.RequestException, ValueError, KeyError):
        raise HTTPException(502, "The official Nifty 500 constituent list is unavailable.") from None


def backtest_universe(req):
    day = today_in_india()
    if req.universe in ("nifty50", "nifty500"):
        index = nifty_constituents(day) if req.universe == "nifty50" else nifty500_constituents(day)
        return [("NSE", symbol, {"instrument_key": f"NSE_EQ|{isin}"}) for symbol, _, isin in index]
    universe = cash_universe(req.market if req.universe == "all" else "BOTH")
    if req.universe == "all":
        return universe
    wanted = {(item.exchange, item.symbol) for item in req.listings}
    return [row for row in universe if row[:2] in wanted]


def advanced_history(symbol, exchange, instrument, years):
    day = today_in_india()
    # The broker caps a request at 2,000 days; step backward without overlapping dates.
    pages = 5 if years == 0 else (2 if years == 5 else 1)
    days = 1900 if years in (0, 5) else min(1900, years * 366 + 330)
    frames = []
    for _ in range(pages):
        try:
            frame = cached_candles(symbol, exchange, instrument, days, day)
        except RuntimeError as error:
            if frames and "no daily candles" in str(error):
                break
            raise
        if frame.empty:
            break
        frames.append(frame)
        day = frame.date.iloc[0].date() - datetime.timedelta(days=1)
    return pd.concat(reversed(frames), ignore_index=True) if frames else pd.DataFrame()


@app.post("/api/backtest/advanced")
def advanced_backtest(req: AdvancedBacktestRequest):
    if req.strategy != "all" and req.strategy not in ADVANCED_RULES:
        raise HTTPException(422, "Choose a supported backtest strategy.")
    listings = backtest_universe(req)
    if not listings:
        raise HTTPException(404, "No matching listings were found for this universe.")
    if req.strategy == "combined_fundamental":
        return {"results":[],"total":len(listings),"checked":0,"next_offset":None,"source":provider_name(),
                "reason":"NOT VALIDATED — point-in-time news and fundamentals are unavailable."}
    batch = listings[req.offset:req.offset + (1 if req.universe == "single" else 3)]
    today = pd.Timestamp(today_in_india())
    start = today - pd.DateOffset(years=req.years) if req.years else None
    try:
        benchmark = advanced_history("Nifty 50", "NSE", {"instrument_key":"NSE_INDEX|Nifty 50"}, req.years)
    except (RuntimeError, OSError, ValueError):
        benchmark = None

    def evaluate(exchange, symbol, instrument):
        try:
            frame = advanced_history(symbol, exchange, instrument, req.years)
            if frame.empty:
                return {"symbol":symbol,"exchange":exchange,"error":"Historical candles unavailable."}
            results = run_backtests(frame, benchmark, req, start)
            if not results:
                return {"symbol":symbol,"exchange":exchange,"error":"Insufficient completed sessions for 60/20/20 testing."}
            if req.universe != "single":
                for result in results:
                    for split in result.get("splits", {}).values():
                        for field in ("curve", "history", "monthly", "annual"):
                            del split[field]
            return {"symbol":symbol,"exchange":exchange,"from":str(frame.date.iloc[0])[:10],
                    "through":str(frame.date.iloc[-1])[:10],"strategies":results}
        except (RuntimeError, OSError, ValueError) as error:
            return {"symbol":symbol,"exchange":exchange,"error":str(error) if "expired" in str(error) else "Historical data unavailable."}

    reports = parallel_market(evaluate, batch)
    if any("expired" in report.get("error", "") for report in reports):
        raise HTTPException(401, f"Reconnect {provider_name()} to continue.")
    offset = req.offset + len(batch)
    return {"results":reports,"total":len(listings),"checked":len(batch),
            "next_offset":offset if offset < len(listings) else None,"source":provider_name(),
            "run_at":datetime.datetime.now(ZoneInfo("Asia/Kolkata")).isoformat()}
