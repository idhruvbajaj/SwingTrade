"""Angel One SmartAPI client for authentication and read-only market data."""
import datetime as dt
import os
import re
import socket
import threading
import time
import uuid
from zoneinfo import ZoneInfo

import requests


HOST = "https://apiconnect.angelone.in"
MASTER = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"
INDIA = ZoneInfo("Asia/Kolkata")
API_KEY = os.getenv("ANGEL_ONE_API_KEY", "").strip()
PUBLIC_IP = os.getenv("ANGEL_ONE_PUBLIC_IP", "").strip()
MASTER_LOCK = threading.Lock()
CANDLE_LOCK = threading.Lock()
_last_candle = 0.0
_master_date = None
_master = {}


class AngelError(RuntimeError):
    pass


def headers(token=None):
    try:
        local_ip = socket.gethostbyname(socket.gethostname())
    except OSError:
        local_ip = "127.0.0.1"
    mac = ":".join(re.findall("..", f"{uuid.getnode():012x}"))
    result = {"Accept": "application/json", "Content-Type": "application/json", "X-UserType": "USER",
              "X-SourceID": "WEB", "X-PrivateKey": API_KEY, "X-ClientLocalIP": local_ip,
              "X-MACAddress": mac}
    if PUBLIC_IP:
        result["X-ClientPublicIP"] = PUBLIC_IP
    if token:
        result["Authorization"] = f"Bearer {token}"
    return result


def request_data(path, send, token, timeout):
    try:
        response = send(HOST + path, headers=headers(token), timeout=timeout, allow_redirects=False)
        body = response.json()
    except (requests.RequestException, ValueError):
        raise AngelError("Angel One did not return a usable response.") from None
    if not isinstance(body, dict):
        raise AngelError("Angel One returned an unexpected response.")
    code = body.get("errorcode")
    if not response.ok or str(body.get("status")).lower() != "true":
        if token is not None and (code in {"AG8001", "AG8002", "AG8003"} or response.status_code == 401):
            raise AngelError("Angel One session expired. Reconnect in the gear menu.")
        if response.status_code == 429:
            raise AngelError("Angel One rate limit reached. Try again shortly.")
        if token is None:
            suffix = f" ({code})" if isinstance(code, str) and re.fullmatch(r"[A-Z]{2}[0-9]{4,6}", code) else ""
            raise AngelError(f"Angel One sign-in failed{suffix}. Check the client code, PIN, and current TOTP.")
        raise AngelError("Angel One could not complete the market-data request.")
    return body.get("data")


def post(path, payload, token=None, *, timeout=12):
    def send(url, **kwargs):
        return requests.post(url, json=payload, **kwargs)
    return request_data(path, send, token, timeout)


def holdings(token):
    data = request_data("/rest/secure/angelbroking/portfolio/v1/getAllHolding", requests.get, token, 10)
    if not isinstance(data, dict) or not isinstance(data.get("holdings"), list):
        raise AngelError("Angel One returned an unexpected holdings response.")
    return data["holdings"]


def login(client_code, pin, totp):
    data = post("/rest/auth/angelbroking/user/v1/loginByPassword",
                {"clientcode": client_code, "password": pin, "totp": totp})
    token = data.get("jwtToken") if isinstance(data, dict) else None
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{20,2500}", token):
        raise AngelError("Angel One did not issue a usable session.")
    return token


def instruments():
    global _master_date, _master
    day = dt.datetime.now(INDIA).date()
    with MASTER_LOCK:
        if _master_date == day:
            return _master
        try:
            response = requests.get(MASTER, timeout=(5, 15), allow_redirects=False)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, list):
                raise ValueError("Invalid master")
        except (requests.RequestException, ValueError):
            if _master:
                return _master
            raise AngelError("Angel One’s instrument list is unavailable. Try again shortly.") from None
        listings = {}
        for row in payload:
            if not isinstance(row, dict):
                continue
            exchange = str(row.get("exch_seg", "")).upper()
            exchange = {"NSE_CM": "NSE", "BSE_CM": "BSE"}.get(exchange, exchange)
            token = str(row.get("token", ""))
            if exchange not in {"NSE", "BSE"} or not token.isascii() or not token.isdigit():
                continue
            symbol = str(row.get("symbol", "")).upper()
            kind = str(row.get("instrumenttype", "")).upper()
            if kind == "AMXIDX":
                for name in (symbol, str(row.get("name", "")).upper()):
                    listings[(exchange, f"INDEX:{name}")] = token
            elif kind in {"", "EQ"} and symbol:
                if exchange == "NSE" and "-" in symbol and not symbol.endswith("-EQ"):
                    continue
                listings[(exchange, symbol.removesuffix("-EQ"))] = token
        if not listings:
            raise AngelError("Angel One’s instrument list contained no supported listings.")
        _master, _master_date = listings, day
        return _master


def instrument_token(exchange, symbol, instrument):
    key = instrument.get("instrument_key", "")
    if key.startswith("NSE_INDEX|"):
        index = key.split("|", 1)[1].upper()
        if index == "NIFTY 50":
            return "99926000"
        return instruments().get(("NSE", f"INDEX:{index}"))
    return instruments().get((exchange, symbol.upper()))


def candles(token, exchange, symbol_token, timeout, *, days=1900, end_date=None):
    global _last_candle
    # SmartAPI allows three candle requests per second per client.
    with CANDLE_LOCK:
        time.sleep(max(0, _last_candle + 0.36 - time.monotonic()))
        _last_candle = time.monotonic()
    now = dt.datetime.combine(end_date, dt.time(23, 59), INDIA) if end_date else dt.datetime.now(INDIA)
    start = (now - dt.timedelta(days=days)).replace(hour=0, minute=0)
    return post("/rest/secure/angelbroking/historical/v1/getCandleData", {
        "exchange": exchange, "symboltoken": symbol_token, "interval": "ONE_DAY",
        "fromdate": start.strftime("%Y-%m-%d %H:%M"), "todate": now.strftime("%Y-%m-%d %H:%M"),
    }, token, timeout=timeout)


def quotes(token, exchange_tokens, timeout=10):
    data = post("/rest/secure/angelbroking/market/v1/quote/", {
        "mode": "FULL", "exchangeTokens": exchange_tokens
    }, token, timeout=timeout)
    return data.get("fetched", []) if isinstance(data, dict) else []


def timestamp(value):
    if not isinstance(value, str) or not value:
        return None
    for pattern in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M"):
        try:
            return dt.datetime.strptime(value, pattern).replace(tzinfo=INDIA).isoformat()
        except ValueError:
            continue
    try:
        parsed = dt.datetime.fromisoformat(value)
        return parsed.replace(tzinfo=INDIA).isoformat() if parsed.tzinfo is None else parsed.isoformat()
    except ValueError:
        return None
