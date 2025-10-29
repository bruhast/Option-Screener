import os
import logging
from datetime import datetime, timedelta
import pandas as pd
from schwab.client import Client
import yf  # Fallback

# === SETUP LOGGING (Render Captures Stdout) ===
logging.basicConfig(level=logging.DEBUG, format='%(asctime)s | %(levelname)s | %(message)s')
log = logging.getLogger(__name__)

# === LOAD CONFIG FROM ENV VARS (Render Style) ===
ACCOUNT_SIZE = int(os.getenv('ACCOUNT_SIZE', 150000))
RISK_PCT = float(os.getenv('RISK_PCT', 0.02))
ACCOUNT_NUMBER = os.getenv('ACCOUNT_NUMBER')
APP_KEY = os.getenv('APP_KEY')
APP_SECRET = os.getenv('APP_SECRET')
TOTP_SECRET = os.getenv('TOTP_SECRET')
DISCORD_WEBHOOK = os.getenv('DISCORD_WEBHOOK')

# === SCHWAB CLIENT ===
client = Client(app_key=APP_KEY, app_secret=APP_SECRET, callback_url="https://127.0.0.1", token_path="schwab_tokens.json")

# Login (tokens persist in Render's ephemeral FS — re-login if needed)
try:
    client.login(totp_secret=TOTP_SECRET)
    log.info("Schwab login successful")
except Exception as e:
    log.error(f"Schwab login failed: {e}")
    exit(1)

# === [Rest of your code: is_market_open, is_trade_day, get_1dte_chain, scan_iron_condor, send_discord] — Same as before ===
# ... (copy from previous version)

# === MAIN SCRIPT RUN ===
def run_agent():
    log.info("AGENT RUN STARTED")

    # Market hours check
    open_ok, market_status = is_market_open()
    if not open_ok:
        log.warning(market_status)
        return

    trade_ok, reason = is_trade_day()
    if not trade_ok:
        log.info(reason)
        return

    calls, puts, exp_date = get_1dte_chain()
    if calls is None:
        log.error("Chain fetch failed")
        return

    ic = scan_iron_condor(calls, puts)
    contracts = int(ACCOUNT_SIZE * RISK_PCT / 200)
    expectancy = contracts * 210

    if ic:
        msg = f"**TRADE DAY** | {exp_date}\n\n**{ic['type']}**\n`{ic['legs']}`\nCredit: **${ic['credit']}** | POP: **{ic['pop']:.1%}**\n\n**{contracts} Contracts**\nRisk: ${contracts*45} | Expectancy: **+${expectancy}**"
    else:
        msg = f"**TRADE DAY** | {exp_date}\n\nNo valid Iron Condor found"

    send_discord(msg)
    log.info("Agent completed")

if __name__ == "__main__":
    run_agent()
