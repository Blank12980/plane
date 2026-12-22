# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
from smtplib import (
    SMTPAuthenticationError,
    SMTPConnectError,
    SMTPRecipientsRefused,
    SMTPSenderRefused,
    SMTPServerDisconnected,
)

# Django imports
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import BadHeaderError, EmailMultiAlternatives, get_connection
from django.core.validators import validate_email
from django.db.models import Case, Q, Value, When

# Third party imports
from rest_framework import status
from rest_framework.response import Response

# Module imports
from .base import BaseAPIView
from plane.license.api.permissions import InstanceSuperAdminPermission
from plane.license.api.serializers import InstanceConfigurationSerializer
from plane.license.api.serializers.configuration import MASKED_SECRET_VALUE
from plane.license.models import InstanceConfiguration
from plane.license.utils.encryption import encrypt_data
from plane.license.utils.instance_value import get_email_configuration
from plane.notifications.email_service import (
    check_test_email_rate_limit,
    invalidate_email_notification_policy,
    parse_smtp_port,
    sanitize_header_value,
    validate_email_from_address,
    validate_smtp_host,
)
from plane.utils.cache import invalidate_cache


class InstanceConfigurationEndpoint(BaseAPIView):
    permission_classes = [InstanceSuperAdminPermission]

    def get(self, request):
        # Never cache configurations in Redis and never return plaintext encrypted secrets.
        instance_configurations = InstanceConfiguration.objects.all()
        serializer = InstanceConfigurationSerializer(instance_configurations, many=True)
        response = Response(serializer.data, status=status.HTTP_200_OK)
        response["Cache-Control"] = "no-store"
        return response

    @invalidate_cache(path="/api/instances/configurations/", user=False)
    @invalidate_cache(path="/api/instances/", user=False)
    def patch(self, request):
        if not isinstance(request.data, dict):
            return Response({"error": "JSON object expected."}, status=status.HTTP_400_BAD_REQUEST)

        if "EMAIL_PORT" in request.data and str(request.data.get("EMAIL_PORT") or "").strip():
            if parse_smtp_port(request.data.get("EMAIL_PORT")) is None:
                return Response(
                    {"error": "EMAIL_PORT must be an integer between 1 and 65535."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        if "EMAIL_HOST" in request.data and str(request.data.get("EMAIL_HOST") or "").strip():
            try:
                validate_smtp_host(str(request.data.get("EMAIL_HOST")))
            except ValueError as exc:
                return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if "EMAIL_FROM" in request.data and str(request.data.get("EMAIL_FROM") or "").strip():
            try:
                validate_email_from_address(str(request.data.get("EMAIL_FROM")))
            except ValueError as exc:
                return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if str(request.data.get("EMAIL_USE_TLS", "0")) == "1" and str(request.data.get("EMAIL_USE_SSL", "0")) == "1":
            return Response(
                {"error": "EMAIL_USE_TLS and EMAIL_USE_SSL cannot both be enabled simultaneously."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        configurations = list(InstanceConfiguration.objects.filter(key__in=request.data.keys()))

        bulk_configurations = []
        touched_smtp = False
        for configuration in configurations:
            value = request.data.get(configuration.key, configuration.value)
            if configuration.category == "SMTP":
                touched_smtp = True
            if configuration.is_encrypted:
                if value is not None and not isinstance(value, str):
                    return Response(
                        {"error": f"{configuration.key} must be a string."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if value == MASKED_SECRET_VALUE:
                    continue
                configuration.value = encrypt_data(value) if value else ""
            else:
                if configuration.key in ("EMAIL_HOST", "EMAIL_FROM", "EMAIL_HOST_USER") and isinstance(value, str):
                    value = sanitize_header_value(value)
                configuration.value = value
            bulk_configurations.append(configuration)

        if bulk_configurations:
            InstanceConfiguration.objects.bulk_update(bulk_configurations, ["value"], batch_size=100)

        if touched_smtp:
            invalidate_email_notification_policy()

        serializer = InstanceConfigurationSerializer(configurations, many=True)
        response = Response(serializer.data, status=status.HTTP_200_OK)
        response["Cache-Control"] = "no-store"
        return response


class DisableEmailFeatureEndpoint(BaseAPIView):
    permission_classes = [InstanceSuperAdminPermission]

    @invalidate_cache(path="/api/instances/configurations/", user=False)
    @invalidate_cache(path="/api/instances/", user=False)
    def delete(self, request):
        try:
            InstanceConfiguration.objects.filter(
                Q(
                    key__in=[
                        "EMAIL_HOST",
                        "EMAIL_HOST_USER",
                        "EMAIL_HOST_PASSWORD",
                        "ENABLE_SMTP",
                        "EMAIL_PORT",
                        "EMAIL_FROM",
                        "EMAIL_USE_TLS",
                        "EMAIL_USE_SSL",
                    ]
                )
            ).update(
                value=Case(
                    When(key="ENABLE_SMTP", then=Value("0")),
                    When(key="EMAIL_PORT", then=Value("587")),
                    When(key="EMAIL_USE_TLS", then=Value("1")),
                    When(key="EMAIL_USE_SSL", then=Value("0")),
                    default=Value(""),
                )
            )
            invalidate_email_notification_policy()
            return Response(status=status.HTTP_200_OK)
        except Exception:
            return Response(
                {"error": "Failed to disable email configuration"},
                status=status.HTTP_400_BAD_REQUEST,
            )


class EmailCredentialCheckEndpoint(BaseAPIView):
    permission_classes = [InstanceSuperAdminPermission]

    def post(self, request):
        if not check_test_email_rate_limit(request.user.id):
            return Response(
                {"error": "Too many test email attempts. Please wait a few minutes."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        receiver_email = sanitize_header_value(
            request.data.get("receiver_email", "") if isinstance(request.data, dict) else ""
        )
        if not receiver_email:
            return Response(
                {"error": "Receiver email is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            validate_email(receiver_email)
        except DjangoValidationError:
            return Response(
                {"error": "Invalid receiver email address"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        (
            EMAIL_HOST,
            EMAIL_HOST_USER,
            EMAIL_HOST_PASSWORD,
            EMAIL_PORT,
            EMAIL_USE_TLS,
            EMAIL_USE_SSL,
            EMAIL_FROM,
        ) = get_email_configuration()

        port = parse_smtp_port(EMAIL_PORT)
        if not (EMAIL_HOST or "").strip() or port is None:
            return Response(
                {"error": "SMTP host and a valid port (1-65535) must be configured first."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            safe_host = validate_smtp_host(EMAIL_HOST)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        use_ssl = str(EMAIL_USE_SSL) == "1"
        use_tls = str(EMAIL_USE_TLS) == "1" and not use_ssl

        connection = get_connection(
            host=safe_host,
            port=port,
            username=EMAIL_HOST_USER or None,
            password=EMAIL_HOST_PASSWORD or None,
            use_tls=use_tls,
            use_ssl=use_ssl,
            timeout=15,
        )
        subject = "Тестовое письмо от Gizmo"
        message = "Это тестовое уведомление отправлено с вашего экземпляра Gizmo для проверки настроек SMTP."
        try:
            msg = EmailMultiAlternatives(
                subject=subject,
                body=message,
                from_email=sanitize_header_value(EMAIL_FROM),
                to=[receiver_email],
                connection=connection,
            )
            msg._gizmo_source = "test"
            msg.send(fail_silently=False)
            return Response({"message": "Email successfully sent."}, status=status.HTTP_200_OK)
        except BadHeaderError:
            return Response({"error": "Invalid email header."}, status=status.HTTP_400_BAD_REQUEST)
        except SMTPAuthenticationError:
            return Response({"error": "Invalid SMTP credentials provided."}, status=status.HTTP_400_BAD_REQUEST)
        except SMTPSenderRefused:
            return Response({"error": "From address was refused by SMTP server."}, status=status.HTTP_400_BAD_REQUEST)
        except SMTPRecipientsRefused:
            return Response({"error": "Recipient address was refused."}, status=status.HTTP_400_BAD_REQUEST)
        except (SMTPConnectError, SMTPServerDisconnected, TimeoutError, ConnectionError, Exception):
            # Avoid returning granular internal network/port error classes (prevents SSRF port-scan oracle)
            return Response(
                {"error": "Could not deliver test email. Check SMTP host, port, TLS/SSL mode, and credentials."},
                status=status.HTTP_400_BAD_REQUEST,
            )
