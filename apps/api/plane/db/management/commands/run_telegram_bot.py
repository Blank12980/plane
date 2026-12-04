# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Standalone long-polling loop for the Gizmo Telegram bot (useful for local/LAN installs without public HTTPS)."""

# Python imports
import time

# Django imports
from django.core.management.base import BaseCommand

# Module imports
from plane.license.models import TELEGRAM_DELIVERY_MODE_POLLING, TelegramSettings
from plane.notifications.telegram_client import TelegramAPIError, redact_bot_token
from plane.notifications.telegram_service import get_bot_client, handle_telegram_update
from plane.settings.redis import redis_instance

POLL_LOCK_KEY = "telegram_bot_poll_lock"


class Command(BaseCommand):
    help = "Run the Gizmo Telegram bot in continuous long-polling mode."

    def add_arguments(self, parser):
        parser.add_argument(
            "--timeout",
            type=int,
            default=25,
            help="Long-polling timeout in seconds (1-30).",
        )

    def handle(self, *args, **options):
        timeout = max(1, min(int(options["timeout"]), 30))
        lock_ttl = timeout + 35
        self.stdout.write(self.style.SUCCESS(f"Starting Telegram bot long-polling (timeout={timeout}s)..."))

        while True:
            row = TelegramSettings.load()
            if not row.enabled:
                time.sleep(5)
                continue
            if row.delivery_mode != TELEGRAM_DELIVERY_MODE_POLLING:
                self.stdout.write("Telegram delivery_mode is not 'polling'; waiting 10s...")
                time.sleep(10)
                continue

            client = get_bot_client()
            if client is None:
                time.sleep(5)
                continue

            # Coordinate with Celery Beat's poll_telegram_updates using the shared Redis lock
            acquired = True
            try:
                acquired = bool(redis_instance().set(POLL_LOCK_KEY, "runner", nx=True, ex=lock_ttl))
            except Exception:
                acquired = True
            if not acquired:
                time.sleep(2)
                continue

            try:
                updates = client.get_updates(offset=row.last_polling_offset, timeout=timeout, limit=50)
                for upd in updates:
                    upd_id = upd.get("update_id")
                    # Persist offset per update BEFORE handling so a poison update cannot stall the loop
                    if isinstance(upd_id, int) and upd_id + 1 > row.last_polling_offset:
                        row.last_polling_offset = upd_id + 1
                        row.save(update_fields=["last_polling_offset", "updated_at"])
                    try:
                        handle_telegram_update(upd)
                    except Exception as exc:
                        self.stderr.write(f"Error handling update {upd_id}: {redact_bot_token(exc)}")
            except KeyboardInterrupt:
                self.stdout.write(self.style.WARNING("Stopping Telegram bot polling."))
                break
            except TelegramAPIError as exc:
                self.stderr.write(f"Telegram API error: {redact_bot_token(exc)}")
                time.sleep(5)
            except Exception as exc:
                self.stderr.write(f"Unexpected error: {redact_bot_token(exc)}")
                time.sleep(5)
            finally:
                try:
                    redis_instance().delete(POLL_LOCK_KEY)
                except Exception:
                    pass
