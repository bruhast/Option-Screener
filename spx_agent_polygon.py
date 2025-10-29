import yaml
import requests
import json
from datetime import datetime, timedelta
import pandas as pd
from polygon import RESTClient

# === LOAD CONFIG ===
with open("config.yaml", "r") as f:
    config = yaml.safe_load(f)

API_KEY = config["api"]["polygon"]
ACCOUNT_SIZE = config["account"]["size"]
RISK_PCT = config["account"]["risk_percent"]
DISCORD_WEBHOOK = config["discord"]["webhook_url"] if config["discord"]["enabled"] else None

client = RESTClient(api_key=API_KEY)

# === REGIME FILTER ===
def is_trade_day():
    today = datetime.now()
    # if today.weekday() == 2:  # Wednesday = 2
    #    return False, "Wednesday - NO TRADE"

    try:
        vix_snapshot = client.get_snapshot_indices("I:VIX")
        vix_price = vix_snapshot.day.vwap if vix_snapshot.day else 0
        if vix_price > 20:
            return False, f"VIX {vix_price:.1f} > 20 - NO TRADE"
    except Exception as e:
        return False, print(f"VIX fetch failed: {e}")

    return True, "TRADE DAY"

# === GET 1DTE CHAIN ===
def get_1dte_chain():
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    try:
        chain = client.list_snapshot_options_chain("SPX", expiration_date=tomorrow)
        calls = []
        puts = []
        for opt in chain:
            if opt.instrument_type == "call":
                calls.append({
                    'strike': opt.strike_price,
                    'bid': opt.market_data.bid_price,
                    'ask': opt.market_data.ask_price,
                    'delta': opt.greeks.delta if opt.greeks else 0
                })
            else:
                puts.append({
                    'strike': opt.strike_price,
                    'bid': opt.market_data.bid_price,
                    'ask': opt.market_data.ask_price,
                    'delta': opt.greeks.delta if opt.greeks else 0
                })
        return pd.DataFrame(calls), pd.DataFrame(puts), tomorrow
    except Exception as e:
        return None, None, f"Chain error: {e}"

# === IRON CONDOR SCAN ===
def scan_iron_condor(calls, puts):
    # Find 30 delta short call
    short_call = calls.iloc[(calls['delta'] - 0.30).abs().argsort()[:1]]
    if short_call.empty: return None
    short_call = short_call.iloc[0]

    # Long call 10 pts higher
    long_call = calls[calls['strike'] == short_call['strike'] + 10]
    if long_call.empty: return None
    long_call = long_call.iloc[0]

    # Short put 30 delta
    short_put = puts.iloc[(puts['delta'] + 0.30).abs().argsort()[:1]]
    if short_put.empty: return None
    short_put = short_put.iloc[0]

    # Long put 10 pts lower
    long_put = puts[puts['strike'] == short_put['strike'] - 10]
    if long_put.empty: return None
    long_put = long_put.iloc[0]

    credit = (short_call['bid'] + short_put['bid'] - long_call['ask'] - long_put['ask'])
    pop = (1 - abs(short_call['delta'])) + (1 - abs(short_put['delta'])) / 2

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
        print("Discord disabled")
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
        print("Discord Alert Sent!")
    except Exception as e:
        print(f"Discord Failed: {e}")

# === MAIN AGENT ===
if __name__ == "__main__":
    print("1DTE SPX AI AGENT RUNNING...")

    trade_ok, reason = is_trade_day()
    if not trade_ok:
        msg = f"NO TRADE\n**Reason**: {reason}"
        send_discord(msg)
        print(msg)
        exit()

    calls, puts, exp_date = get_1dte_chain()
    if calls is None:
        msg = "Chain fetch failed"
        send_discord(msg)
        print(msg)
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
    print(msg)
