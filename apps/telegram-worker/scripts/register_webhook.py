import getpass
import json
import urllib.request


def main():
    base = input("Worker URL (https://...): ").strip().rstrip("/")
    if not base.startswith("https://"):
        raise SystemExit("HTTPS required")
    token = getpass.getpass("BotFather token: ")
    secret = getpass.getpass("TELEGRAM_WEBHOOK_SECRET: ")

    def call(method, data):
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/{method}",
            data=json.dumps(data).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                result = json.load(response)
        except Exception:
            raise SystemExit(f"{method}: request failed; check token/network") from None
        if not result.get("ok"):
            raise SystemExit(f"{method}: Bot API rejected request")
        return result["result"]

    call(
        "setWebhook",
        {
            "url": base + "/webhooks/telegram",
            "secret_token": secret,
            "allowed_updates": ["message"],
            "max_connections": 10,
            "drop_pending_updates": False,
        },
    )
    info = call("getWebhookInfo", {})
    print("URL:", info.get("url"))
    print("Pending:", info.get("pending_update_count"))
    print("Last error date:", info.get("last_error_date"))


if __name__ == "__main__":
    main()
