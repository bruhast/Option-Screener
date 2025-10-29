import yaml
import requests
import json
import logging
from datetime import datetime, timedelta
import pandas as pd
from schwab.client import Client  # pip install schwab-py
#import yf  # Fallback for non-Schwab data if needed

# === SETUP LOGGING ===
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s | %(levelname)s | %(message)s',
    handlers=[
        logging.FileHandler("agent.log"),
        logging.StreamHandler()
    ]
)
log = logging.getLogger(__name__)

# === LOAD CONFIG ===
try:
    with open("config.yaml", "r") as f:
        config = yaml.safe_load(f)
    log.info("Config loaded")
except Exception as e:
    log.error(f"Config load failed: {e}")
    exit()

ACCOUNT_SIZE = config["account"]["size"]
RISK_PCT = config["account"]["risk_percent"]
ACCOUNT_NUMBER = config["account"]["number"]
APP_KEY = config["schwab"]["app_key"]
APP_SECRET = config["schwab"]["app_secret"]
TOTP_SECRET = config["schwab"]["totp_secret"]
DISCORD_WEBHOOK = config["discord"]["webhook_url"] if config["discord"]["enabled"] else None

# === SCHWAB CLIENT ===
client = Client(
    app_key=APP_KEY,
    app_secret=APP_SECRET,
    callback_url="https://127.0.0.1",
    token_path="schwab_tokens.json"
)

# Login (runs once, saves tokens)
try:
    client.login(totp_secret=TOTP_SECRET)
    log.info("Schwab login successful")
except Exception as e:
    log.error(f"Schwab login failed: {e}")
    exit()

# === MARKET HOURS CHECK ===
def is_market_open():
    now = datetime.now()
    if now.weekday() >= 5:
        return False, "Weekend"
    open_time = now.replace(hour=9, minute=30, second=0, microsecond=0)
    close_time = now.replace(hour=16, minute=15, second=0, microsecond=0)
    if open_time <= now <= close_time:
        return True, "Market Open"
    else:
        return False, f"Market Closed | Now: {now.strftime('%H:%M ET')}"

# === REGIME FILTER (VIX via Schwab API) ===
def is_trade_day():
    today = datetime.now()
    # if today.weekday() == 2:
    #    return False, "Wednesday - NO TRADE"

    try:
        vix_quotes = client.get_quotes("VIX")
        vix = vix_quotes["VIX"]["last"]
        log.info(f"VIX from Schwab: {vix}")
        if vix > 20:
            return False, f"VIX {vix:.1f} > 20 - NO TRADE"
    except Exception as e:
        log.warning(f"VIX fetch failed: {e}")
        return False, "VIX fetch failed"

    return True, "TRADE DAY"

# === GET 1DTE CHAIN FROM SCHWAB API ===
def get_1dte_chain():
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    log.info(f"Fetching 1DTE chain for {tomorrow}")

    try:
        # Get SPX option chain
        chain_response = client.get_option_chain(
            symbol="SPX",
            contract_type="ALL",  # Calls + Puts
            strike_count=100,  # Around ATM
            include_quotes=True,
            to_date=tomorrow
        )
        log.debug(f"Chain response keys: {chain_response.keys()}")

        if not chain_response or 'callExpDateMap' not in chain_response:
            return None, None, "No chain data"

        # Parse calls and puts
        calls = []
        puts = []
        for exp_date, strikes in chain_response['callExpDateMap'].items():
            if tomorrow not in exp_date:
                continue
            for strike, options in strikes.items():
                for opt in options:
                    calls.append({
                        'strike': float(strike),
                        'bid': opt.get('bid', 0),
                        'ask': opt.get('ask', 0),
                        'delta': opt.get('delta', 0)
                    })

        for exp_date, strikes in chain_response['putExpDateMap'].items():
            if tomorrow not in exp_date:
                continue
            for strike, options in strikes.items():
                for opt in options:
                    puts.append({
                        'strike': float(strike),
                        'bid': opt.get('bid', 0),
                        'ask': opt.get('ask', 0),
                        'delta': opt.get('delta', 0)
                    })

        log.info(f"Processed: {len(calls)} calls, {len(puts)} puts")
        if not calls or not puts:
            return None, None, "No bid/ask data"

        return pd.DataFrame(calls), pd.DataFrame(puts), tomorrow

    except Exception as e:
        log.error(f"Schwab chain fetch error: {e}")
        return None, None, f"Error: {e}"

# === IRON CONDOR SCAN ===
def scan_iron_condor(calls, puts):
    if calls.empty or puts.empty:
        log.warning("Empty calls/puts")
        return None

    calls = calls.sort_values('delta', ascending=False)
    puts = puts.sort_values('delta')

    try:
        short_call_idx = (calls['delta'] - 0.30).abs().idxmin()
        short_call = calls.loc[short_call_idx]
        log.debug(f"Short Call: Strike {short_call['strike']}, Delta {short_call['delta']:.3f}")
    except:
        log.warning("No 30 delta call")
        return None

    long_call = calls[calls['strike'] == short_call['strike'] + 10]
    if long_call.empty:
        log.warning("No long call +10")
        return None
    long_call = long_call.iloc[0]

    try:
        short_put_idx = (puts['delta'] + 0.30).abs().idxmin()
        short_put = puts.loc[short_put_idx]
        log.debug(f"Short Put: Strike {short_put['strike']}, Delta {short_put['delta']:.3f}")
    except:
        log.warning("No 30 delta put")
        return None

    long_put = puts[puts['strike'] == short_put['strike'] - 10]
    if long_put.empty:
        log.warning("No long put -10")
        return None
    long_put = long_put.iloc[0]

    credit = (short_call['bid'] + short_put['bid'] - long_call['ask'] - long_put['ask'])
    pop = (1 - abs(short_call['delta'])) + (1 - abs(short_put['delta'])) / 2

    log.info(f"Credit: ${credit:.2f} | POP: {pop:.1%}")

    if credit >= 1.80 and pop >= 0.70:
        return {
            "type": "Iron Condor",
            "legs": f"{int(long_put['strike'])}P/{int(short_put['strike'])}P + {int(short_call['strike'])}C/{int(long_call['strike'])}C",
            "credit": round(credit, 2),
            "pop": round(pop, 3)
        }
    return None

# === DISCORD ALERT ===
def send_discord(message):
    if not DISCORD_WEBHOOK:
        log.info("Discord disabled")
        return
    payload = {
        "embeds": [{
            "title": "1DTE SPX AI AGENT",
            "description": message,
            "color": 3066993,
            "timestamp": datetime.utcnow().isoformat()
        }]
    }
    try:
        requests.post(DISCORD_WEBHOOK, json=payload)
        log.info("Discord Alert Sent")
    except Exception as e:
        log.error(f"Discord Failed: {e}")

# === MAIN ===
if __name__ == "__main__":
    log.info("AGENT STARTED - SCHWAB API")

    # Market hours
    open_ok, market_status = is_market_open()
    if not open_ok:
        msg = f"NO SCAN\n**Reason**: {market_status}"
        send_discord(msg)
        log.warning(msg)
        exit()

    trade_ok, reason = is_trade_day()
    if not trade_ok:
        msg = f"NO TRADE\n**Reason**: {reason}"
        send_discord(msg)
        log.info(msg)
        exit()

    calls, puts, exp_date = get_1dte_chain()
    if calls is None:
        msg = f"Chain fetch failed: {puts}"
        send_discord(msg)
        log.error(msg)
        exit()

    ic = scan_iron_condor(calls, puts)
    contracts = int(ACCOUNT_SIZE * RISK_PCT / 200)
    expectancy = contracts * 210

    if ic:
        msg = f"**TRADE DAY** | {exp_date}\n\n" \
              f"**{ic['type']}**\n" \
              f"`{ic['legs']}`\n" \
              f"Credit: **${ic['credit']}** | POP: **{ic['pop']:.1%}**\n\n" \
              f"**{contracts} Contracts**\n" \
              f"Risk: ${contracts*45} | Expectancy: **+${expectancy}**"
    else:
        msg = f"**TRADE DAY** | {exp_date}\n\nNo valid Iron Condor found"

    send_discord(msg)
    log.info("Agent completed")
