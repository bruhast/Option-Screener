import requests
import json

def send_discord_alert(message, config):
    if not config['discord']['enabled']:
        return

    webhook_url = config['discord']['webhook_url']
    data = {
        "content": None,
        "embeds": [{
            "title": "🤖 1DTE SPX AI AGENT",
            "description": message,
            "color": 3066993,  # Green
            "timestamp": __import__('datetime').datetime.utcnow().isoformat()
        }]
    }
    try:
        requests.post(webhook_url, data=json.dumps(data), headers={"Content-Type": "application/json"})
        print("✅ Discord Alert Sent!")
    except Exception as e:
        print(f"❌ Discord Error: {e}")
