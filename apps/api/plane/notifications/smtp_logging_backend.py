# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""SMTP email backend with opt-in verbose delivery logging to SmtpDeliveryLog."""

# Python imports
import time

# Django imports
from django.core.mail.backends.smtp import EmailBackend as DjangoSMTPEmailBackend

# Module imports
from plane.license.models import SMTP_LOG_STATUS_FAILED, SMTP_LOG_STATUS_SENT
from plane.notifications.delivery_logging import (
    is_smtp_verbose_logging_enabled,
    record_smtp_delivery_log,
)


def _elapsed_ms(start: float) -> int:
    return max(0, int(round((time.monotonic() - start) * 1000)))


class LoggingSMTPEmailBackend(DjangoSMTPEmailBackend):
    """Drop-in replacement for Django's SMTP backend capturing full delivery logs when enabled."""

    def send_messages(self, email_messages):
        if not email_messages:
            return 0
        if not is_smtp_verbose_logging_enabled():
            return super().send_messages(email_messages)

        msg_list = list(email_messages)
        num_sent = 0
        with self._lock:
            open_start = time.monotonic()
            try:
                new_conn_created = self.open()
            except Exception as exc:
                open_ms = _elapsed_ms(open_start)
                err = f"{type(exc).__name__}: {exc}"
                for message in msg_list:
                    record_smtp_delivery_log(
                        message=message,
                        status=SMTP_LOG_STATUS_FAILED,
                        smtp_host=self.host,
                        smtp_port=self.port,
                        use_tls=self.use_tls,
                        use_ssl=self.use_ssl,
                        error_message=err,
                        password=self.password,
                        duration_ms=open_ms,
                    )
                if not self.fail_silently:
                    raise
                return 0

            if not self.connection or new_conn_created is None:
                open_ms = _elapsed_ms(open_start)
                for message in msg_list:
                    record_smtp_delivery_log(
                        message=message,
                        status=SMTP_LOG_STATUS_FAILED,
                        smtp_host=self.host,
                        smtp_port=self.port,
                        use_tls=self.use_tls,
                        use_ssl=self.use_ssl,
                        error_message="SMTP connection could not be opened.",
                        password=self.password,
                        duration_ms=open_ms,
                    )
                return 0

            try:
                for message in msg_list:
                    msg_start = time.monotonic()
                    try:
                        sent = self._send(message)
                    except Exception as exc:
                        record_smtp_delivery_log(
                            message=message,
                            status=SMTP_LOG_STATUS_FAILED,
                            smtp_host=self.host,
                            smtp_port=self.port,
                            use_tls=self.use_tls,
                            use_ssl=self.use_ssl,
                            error_message=f"{type(exc).__name__}: {exc}",
                            password=self.password,
                            duration_ms=_elapsed_ms(msg_start),
                        )
                        raise

                    duration_ms = _elapsed_ms(msg_start)
                    if sent:
                        num_sent += 1
                        record_smtp_delivery_log(
                            message=message,
                            status=SMTP_LOG_STATUS_SENT,
                            smtp_host=self.host,
                            smtp_port=self.port,
                            use_tls=self.use_tls,
                            use_ssl=self.use_ssl,
                            duration_ms=duration_ms,
                        )
                    else:
                        record_smtp_delivery_log(
                            message=message,
                            status=SMTP_LOG_STATUS_FAILED,
                            smtp_host=self.host,
                            smtp_port=self.port,
                            use_tls=self.use_tls,
                            use_ssl=self.use_ssl,
                            error_message="SMTP delivery did not complete (empty recipients or suppressed SMTP error).",
                            password=self.password,
                            duration_ms=duration_ms,
                        )
            finally:
                if new_conn_created:
                    self.close()

        return num_sent
