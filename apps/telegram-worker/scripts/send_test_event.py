import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.request
import uuid


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main():
    url = os.environ["WORKER_URL"].rstrip("/") + "/webhooks/tracker"
    secret = os.environ["TRACKER_HMAC_SECRET"].encode("utf-8")
    event = {
        "delivery_id": os.environ.get("DELIVERY_ID") or str(uuid.uuid4()),
        "type": "issue.assigned",
        "chat_id": int(os.environ["TEST_CHAT_ID"]),
        "issue_key": os.environ.get("ISSUE_KEY") or "WEB-123",
        "title": "Тест интеграции Gizmo × Cloudflare Worker",
        "status": "Open",
    }
    raw = json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ts = str(int(time.time()))
    sig = hmac.new(secret, ts.encode("ascii") + b"." + raw, hashlib.sha256).hexdigest()
    req = urllib.request.Request(
        url,
        data=raw,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Gizmo-Timestamp": ts,
            "X-Gizmo-Signature": "v1=" + sig,
        },
    )

    print("delivery_id:", event["delivery_id"])
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=25) as response:
            result = json.loads(response.read(4096))
            print("HTTP", response.status, "status:", result.get("status"))
            if response.status != 200 or result.get("status") != "sent":
                raise RuntimeError("Unexpected delivery response")
    except urllib.error.HTTPError as exc:
        print("HTTP", exc.code, "Retry-After:", exc.headers.get("Retry-After"))
        raise SystemExit(1)
    except (urllib.error.URLError, TimeoutError):
        print("Network failure; keep delivery_id for retry")
        raise SystemExit(2)


if __name__ == "__main__":
    main()
