# SwingTrade AI v4 — Upstox Edition

A responsive NSE/BSE swing-trading research dashboard using Upstox Developer API. Includes individual stock analysis, a Top 10 technical scanner over configured NSE/BSE cash equities, and a daily-candle strategy backtest.

## Features
- Secure Upstox OAuth 2.0 authorization-code login. The user signs in on Upstox; this app never asks for the Upstox password or OTP.
- Backend exchanges the single-use authorization code for an access token and stores it locally in `upstox_token.json` (file permissions restricted where supported).
- Upstox Historical Candle Data V3 for daily OHLCV and LTP Quotes V3 for current market price.
- RSI, MACD, EMA/SMA, ADX approximation, Bollinger Bands and Supertrend approximation.
- Risk-based position sizing capped by both risk budget and available capital.
- Top 10 technical momentum scanner.
- Company fundamentals from Upstox via ISIN. FMP is an optional fallback and news provider. If key fundamental fields are unavailable, the app does not fabricate a fundamental score or show a BUY CANDIDATE.
- Historical EMA 9/21 crossover backtest with trade log, win rate, profit factor and drawdown.
- No order placement or automatic trading.

## Android installation (PWA)
The app is installable on Android from Chrome after it is hosted on an HTTPS address (or run locally on the same phone using a suitable local Python environment). It is not an APK and does not place orders.

1. Deploy/run the app on a trusted computer or HTTPS server. Keep the Upstox client secret and token on that server; never put them in the browser.
2. Open the app's HTTPS URL in Chrome on your Android phone.
3. Open Chrome menu (⋮) and choose **Install app** or **Add to Home screen**.
4. Launch **SwingTrade AI** from the new home-screen icon.

The app shell can load from cache, but live quotes, analysis, scanner and Upstox login require an internet connection and a running backend. Configure the Upstox OAuth redirect URI to the exact public HTTPS callback URL when hosted remotely, and use that same URL in `.env`. Do not use the example localhost redirect for a cloud deployment.

## Setup
Python 3.10+ recommended.

1. Create an app at https://account.upstox.com/developer/apps
2. Set the redirect URI in the Upstox Developer App to exactly:
   `http://127.0.0.1:8000/auth/upstox/callback`
3. Copy `.env.example` to `.env` and enter your Upstox API key (`client_id`) and API secret (`client_secret`).

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
# Copy .env.example to .env, then edit .env
uvicorn app:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000 and click **Connect Upstox**. Complete login on the official Upstox page. The app receives the authorization code through the registered callback and exchanges it on the server. Access tokens expire; reconnect when the app reports an expired token.

**Important:** The redirect URI must match exactly, including host, port, path and scheme. If you use a different address, update both the Upstox Developer App and `.env`. OAuth state validation is in place. This local callback is designed for a single-user local installation.

## Import NSE/BSE instruments
Open the **Upstox connection & instrument setup** section and click **Refresh NSE/BSE instruments**. The app downloads Upstox's official complete BOD JSON instrument file and filters `NSE`/`BSE` equity (`EQ`) instruments. The scanner then checks this imported universe. The instrument master is refreshed daily by Upstox; refresh periodically to keep symbol-to-instrument-key mappings current.

Upstox recommends `instrument_key` as the unique instrument identifier. The app stores a local `instruments.json` mapping with `NSE:SYMBOL` / `BSE:SYMBOL` keys.

## Backtest assumptions and limitations
- Daily EMA 9/21 bullish crossover with close above SMA50.
- Entry at the next trading session's open.
- Stop: 2x ATR below signal-day close, with a 7% maximum stop distance.
- Target: 2R. If stop and target both trade in the same daily candle, stop is assumed first.
- Position size: 1% of current cash risk, capped by cash available.
- Excludes brokerage, STT, GST, stamp duty, slippage, dividends and corporate-action adjustments. Historical results are not predictive.

## Scanner
Run manually from the Scanner tab. It checks the imported NSE/BSE cash-equity universe. Large scans can take time and may encounter API/network errors. It is not automatically scheduled to run every morning.

## Production and safety
This is a research prototype, not a SEBI-registered investment adviser. It does not place orders. Validate API responses, instrument keys, data quality, indicators and risk calculations before relying on it. Do not expose the local server to the public internet. A public deployment would require HTTPS, proper user authentication, secure token encryption/storage, CSRF protections, rate limiting, logging, monitoring and security review.

Never share your Upstox API secret, access token, password or OTP in ChatGPT or email. Keep `.env` and `upstox_token.json` private.

## Official Upstox documentation
- Authentication: https://upstox.com/developer/api-documentation/authentication/
- Historical Candle Data V3: https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/
- LTP Quotes V3: https://upstox.com/developer/api-documentation/ltp-v3/
- Instruments: https://upstox.com/developer/api-documentation/instruments/
- Rate limits: https://upstox.com/developer/api-documentation/rate-limiting/

### Angel One SmartAPI (optional)

Set `ANGEL_ONE_API_KEY` in the server environment and redeploy. The encrypted session also uses the existing `UPSTOX_CLIENT_SECRET` server secret. In the gear menu, open **Connect Angel One** and sign in with your client code, PIN and current authenticator code. The app forwards these to SmartAPI over HTTPS and stores only the encrypted broker session in a Secure, HttpOnly cookie. Use the provider selector to switch quotes and candles between brokers. Company fundamentals and corporate actions use Upstox. Neither connector places orders.
