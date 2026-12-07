"""Read a HAR capture: list the request sequence, turn an entry into an endpoint, save a response as a fixture."""
import base64
import json
from pathlib import Path


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def summarize(har, contains=""):
    rows = []
    for i, e in enumerate(har["log"]["entries"]):
        req, res = e["request"], e["response"]
        if contains and contains not in req["url"]:
            continue
        post = req.get("postData") or {}
        rows.append({
            "i": i,
            "method": req["method"],
            "url": req["url"].split("?")[0],
            "status": res["status"],
            "query": {q["name"]: q["value"] for q in req.get("queryString", [])},
            "form": {p["name"]: p.get("value", "") for p in post.get("params", [])} or post.get("text", ""),
            # Names only: cookie values are session secrets.
            "sends_cookies": [c["name"] for c in req.get("cookies", [])],
            "sets_cookies": [c["name"] for c in res.get("cookies", [])],
            "mime": res.get("content", {}).get("mimeType", ""),
        })
    return rows


SKIP_HEADERS = {"cookie", "content-length", "host", "connection", "accept-encoding"}


def to_endpoint(har, i):
    """Config snippet for entry i. Stays pending_capture until you have replayed it outside the browser."""
    req = har["log"]["entries"][i]["request"]
    post = req.get("postData") or {}
    return {
        "status": "pending_capture",
        "method": req["method"],
        "url": req["url"],
        "headers": {h["name"]: h["value"] for h in req["headers"]
                    if h["name"].lower() not in SKIP_HEADERS and not h["name"].startswith(":")},
        "form": {p["name"]: p.get("value", "") for p in post.get("params", [])},
        "note": f"from HAR entry {i}; replace per-request values with {{placeholders}}",
    }


def save_fixture(har, i, out):
    content = har["log"]["entries"][i]["response"]["content"]
    text = content.get("text", "")
    data = base64.b64decode(text) if content.get("encoding") == "base64" else text.encode("utf-8")
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_bytes(data)
    return len(data)
