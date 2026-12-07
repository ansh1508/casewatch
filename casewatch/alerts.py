import requests


def send_telegram(text: str, secret: dict):
    """secret = {"bot_token": ..., "chat_id": ...}. Errors never include the URL, which holds the token."""
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{secret['bot_token']}/sendMessage",
            json={"chat_id": secret["chat_id"], "text": text}, timeout=10,
        )
    except requests.RequestException as e:
        raise RuntimeError(f"telegram: {type(e).__name__}") from None
    if not r.ok:
        raise RuntimeError(f"telegram: HTTP {r.status_code}")
