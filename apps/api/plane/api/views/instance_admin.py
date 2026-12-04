# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Public API (/api/v1/instance/...) endpoints strictly for Instance Super Administrators (role 20).

Security invariants:
- Requires explicit `instance:admin` token scope (never granted to legacy unscoped tokens).
- Requires an unbound API token (`api_token.workspace_id is None`).
- Requires `InstanceAdmin(role >= 20)` (`InstanceSuperAdminV1Permission`).
- Never returns decrypted secrets (SMTP passwords, Telegram bot tokens, webhook secrets, OAuth secrets).
- Sets `Cache-Control: no-store` on all responses.
"""

# Python imports
import re
from smtplib import (
    SMTPAuthenticationError,
    SMTPConnectError,
    SMTPRecipientsRefused,
    SMTPSenderRefused,
    SMTPServerDisconnected,
)

# Django imports
import pytz
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import BadHeaderError, EmailMultiAlternatives, get_connection
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone

# Third party imports
from rest_framework import status
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

# Module imports
from plane.api.permissions import get_request_token
from plane.api.views.base import BaseAPIView
from plane.api.views.workspace_admin import (
    ALLOWED_WORKSPACE_ROLES,
    cascade_workspace_member_removal,
    cascade_workspace_member_role_change,
    serialize_workspace_settings,
)
from plane.db.models import APIToken, Session, User, UserTelegramLink, Workspace, WorkspaceMember
from plane.db.models.api import API_TOKEN_SOURCE_MCP, API_TOKEN_SOURCE_OAUTH
from plane.license.api.views.notifications import (
    EmailNotificationSettingsSerializer,
    apply_telegram_settings_update,
    email_notifications_admin_payload,
    telegram_admin_payload,
)
from plane.license.models import (
    INSTANCE_SUPER_ADMIN_ROLE,
    TELEGRAM_DELIVERY_MODE_WEBHOOK,
    EmailNotificationSettings,
    Instance,
    InstanceAdmin,
    InstanceConfiguration,
    McpSettings,
    TelegramSettings,
)
from plane.license.utils.encryption import encrypt_data
from plane.license.utils.instance_value import get_configuration_value, get_email_configuration
from plane.notifications.email_service import (
    check_test_email_rate_limit,
    invalidate_email_notification_policy,
    parse_smtp_port,
    sanitize_header_value,
    validate_email_from_address,
    validate_smtp_host,
)
from plane.notifications.telegram_client import (
    TelegramAPIError,
    TelegramBotClient,
    is_valid_bot_token_format,
)
from plane.notifications.telegram_service import (
    compute_default_webhook_url,
    ensure_webhook_secret,
    get_bot_client,
    invalidate_telegram_policy,
    unlink_user_telegram,
    validate_webhook_url,
)
from plane.utils.cache import invalidate_cache
from plane.utils.mcp import McpSettingsSerializer, get_mcp_policy, invalidate_mcp_policy

WORKSPACE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,47}$")

SAFE_INSTANCE_CONFIG_FLAGS = (
    "ENABLE_SIGNUP",
    "DISABLE_WORKSPACE_CREATION",
    "ENABLE_EMAIL_PASSWORD",
    "ENABLE_MAGIC_LINK_LOGIN",
    "IS_INTERCOM_ENABLED",
)


def _no_store(data, status_code=status.HTTP_200_OK) -> Response:
    response = Response(data, status=status_code)
    response["Cache-Control"] = "no-store"
    return response


class InstanceSuperAdminV1Permission(BasePermission):
    """Requires an active Instance Super Administrator (role == 20) using an unbound API token."""

    message = "Instance super administrator privileges and an unbound token with 'instance:admin' are required."

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated or not request.user.is_active:
            return False
        api_token = get_request_token(request)
        if api_token is None or api_token.workspace_id is not None:
            self.message = "Instance administration requires an unbound API token (all workspaces)."
            return False
        instance = Instance.objects.first()
        if instance is None:
            return False
        return InstanceAdmin.objects.using("default").filter(
            instance=instance,
            user=request.user,
            role__gte=INSTANCE_SUPER_ADMIN_ROLE,
        ).exists()


class SuperAdminBaseAPIView(BaseAPIView):
    permission_classes = [InstanceSuperAdminV1Permission]
    token_scopes = {
        "GET": "instance:admin",
        "POST": "instance:admin",
        "PATCH": "instance:admin",
        "PUT": "instance:admin",
        "DELETE": "instance:admin",
    }


def _instance_info_payload(instance: Instance) -> dict:
    values = get_configuration_value([{"key": k, "default": "0"} for k in SAFE_INSTANCE_CONFIG_FLAGS])
    flags = {k: str(v) == "1" for k, v in zip(SAFE_INSTANCE_CONFIG_FLAGS, values)}
    return {
        "id": str(instance.id),
        "instance_name": instance.instance_name,
        "instance_id": instance.instance_id,
        "current_version": instance.current_version,
        "edition": instance.edition,
        "is_telemetry_enabled": bool(instance.is_telemetry_enabled),
        "whitelist_emails": instance.whitelist_emails or "",
        "is_setup_done": bool(instance.is_setup_done),
        "workspace_count": Workspace.objects.filter(deleted_at__isnull=True).count(),
        "user_count": User.objects.filter(is_bot=False).count(),
        "flags": flags,
    }


class InstanceInfoV1Endpoint(SuperAdminBaseAPIView):
    """Read or update core instance metadata and safe boolean instance flags."""

    model = Instance

    def get(self, request):
        instance = Instance.objects.first()
        if instance is None:
            return _no_store({"error": "Instance is not initialized."}, status.HTTP_404_NOT_FOUND)
        return _no_store(_instance_info_payload(instance))

    @invalidate_cache(path="/api/instances/", user=False)
    @invalidate_cache(path="/api/instances/configurations/", user=False)
    def patch(self, request):
        if not isinstance(request.data, dict):
            return _no_store({"error": "JSON object expected."}, status.HTTP_400_BAD_REQUEST)
        instance = Instance.objects.first()
        if instance is None:
            return _no_store({"error": "Instance is not initialized."}, status.HTTP_404_NOT_FOUND)

        allowed = {"instance_name", "is_telemetry_enabled", "whitelist_emails", "flags"}
        unknown = set(request.data.keys()) - allowed
        if unknown:
            return _no_store(
                {"error": f"Unsupported fields: {', '.join(sorted(unknown))}"},
                status.HTTP_400_BAD_REQUEST,
            )

        updated = []
        if "instance_name" in request.data:
            name = request.data["instance_name"]
            if not isinstance(name, str) or not (1 <= len(name.strip()) <= 255):
                return _no_store({"instance_name": "Must be 1..255 characters."}, status.HTTP_400_BAD_REQUEST)
            instance.instance_name = name.strip()
            updated.append("instance_name")

        if "is_telemetry_enabled" in request.data:
            val = request.data["is_telemetry_enabled"]
            if not isinstance(val, bool):
                return _no_store({"is_telemetry_enabled": "Must be a boolean."}, status.HTTP_400_BAD_REQUEST)
            instance.is_telemetry_enabled = val
            updated.append("is_telemetry_enabled")

        if "whitelist_emails" in request.data:
            val = request.data["whitelist_emails"]
            if val is not None and (not isinstance(val, str) or len(val) > 5000):
                return _no_store({"whitelist_emails": "Must be a string up to 5000 chars or null."}, status.HTTP_400_BAD_REQUEST)
            instance.whitelist_emails = val
            updated.append("whitelist_emails")

        if "flags" in request.data:
            flags = request.data["flags"]
            if not isinstance(flags, dict):
                return _no_store({"flags": "Must be an object."}, status.HTTP_400_BAD_REQUEST)
            bad_flags = set(flags.keys()) - set(SAFE_INSTANCE_CONFIG_FLAGS)
            if bad_flags:
                return _no_store({"flags": f"Unknown flags: {', '.join(sorted(bad_flags))}"}, status.HTTP_400_BAD_REQUEST)
            for key, flag_val in flags.items():
                if not isinstance(flag_val, bool):
                    return _no_store({"flags": f"Flag '{key}' must be a boolean."}, status.HTTP_400_BAD_REQUEST)
        else:
            flags = None

        with transaction.atomic():
            if updated:
                instance.save(update_fields=[*updated, "updated_at"])
            if flags is not None:
                for key, flag_val in flags.items():
                    category = (
                        "WORKSPACE_MANAGEMENT"
                        if key == "DISABLE_WORKSPACE_CREATION"
                        else ("INTERCOM" if key == "IS_INTERCOM_ENABLED" else "AUTHENTICATION")
                    )
                    InstanceConfiguration.objects.update_or_create(
                        key=key,
                        defaults={"value": "1" if flag_val else "0", "category": category, "is_encrypted": False},
                    )

        return _no_store(_instance_info_payload(instance))


class InstanceSmtpV1Endpoint(SuperAdminBaseAPIView):
    """Read and update SMTP server settings (password write-only) and EmailNotificationSettings policy."""

    model = EmailNotificationSettings

    def get(self, request):
        return _no_store(email_notifications_admin_payload())

    @invalidate_cache(path="/api/instances/", user=False)
    @invalidate_cache(path="/api/instances/configurations/", user=False)
    def patch(self, request):
        if not isinstance(request.data, dict):
            return _no_store({"error": "JSON object expected."}, status.HTTP_400_BAD_REQUEST)

        smtp_fields = {
            "enable_smtp",
            "email_host",
            "email_port",
            "email_host_user",
            "email_host_password",
            "clear_email_password",
            "email_from",
            "email_use_tls",
            "email_use_ssl",
        }
        policy_fields = {
            "enabled",
            "default_user_enabled",
            "allow_immediate_delivery",
            "batch_interval_minutes",
            "include_comment_body",
            "rate_limit_per_user_per_hour",
        }
        unknown = set(request.data.keys()) - (smtp_fields | policy_fields)
        if unknown:
            return _no_store(
                {"error": f"Unsupported fields: {', '.join(sorted(unknown))}"},
                status.HTTP_400_BAD_REQUEST,
            )

        if request.data.get("email_use_tls") is True and request.data.get("email_use_ssl") is True:
            return _no_store(
                {"error": "email_use_tls and email_use_ssl cannot both be true."},
                status.HTTP_400_BAD_REQUEST,
            )

        # Validate SMTP fields first before any DB write
        smtp_updates: dict[str, tuple[str, bool]] = {}
        if "enable_smtp" in request.data:
            if not isinstance(request.data["enable_smtp"], bool):
                return _no_store({"enable_smtp": "Must be a boolean."}, status.HTTP_400_BAD_REQUEST)
            smtp_updates["ENABLE_SMTP"] = ("1" if request.data["enable_smtp"] else "0", False)

        if "email_host" in request.data:
            val = request.data["email_host"]
            if not isinstance(val, str) or len(val) > 255:
                return _no_store({"email_host": "Must be a string up to 255 chars."}, status.HTTP_400_BAD_REQUEST)
            if val.strip():
                try:
                    val = validate_smtp_host(val)
                except ValueError as exc:
                    return _no_store({"email_host": str(exc)}, status.HTTP_400_BAD_REQUEST)
            smtp_updates["EMAIL_HOST"] = (val.strip(), False)

        if "email_port" in request.data:
            port = parse_smtp_port(request.data["email_port"])
            if port is None:
                return _no_store({"email_port": "Must be an integer 1..65535."}, status.HTTP_400_BAD_REQUEST)
            smtp_updates["EMAIL_PORT"] = (str(port), False)

        if "email_host_user" in request.data:
            val = request.data["email_host_user"]
            if not isinstance(val, str) or len(val) > 255:
                return _no_store({"email_host_user": "Must be a string up to 255 chars."}, status.HTTP_400_BAD_REQUEST)
            smtp_updates["EMAIL_HOST_USER"] = (sanitize_header_value(val), False)

        if request.data.get("clear_email_password") is True:
            smtp_updates["EMAIL_HOST_PASSWORD"] = ("", True)
        elif "email_host_password" in request.data:
            val = request.data["email_host_password"]
            if not isinstance(val, str) or len(val) > 512:
                return _no_store({"email_host_password": "Must be a string up to 512 chars."}, status.HTTP_400_BAD_REQUEST)
            if val:
                smtp_updates["EMAIL_HOST_PASSWORD"] = (encrypt_data(val), True)

        if "email_from" in request.data:
            val = request.data["email_from"]
            if not isinstance(val, str) or len(val) > 255:
                return _no_store({"email_from": "Must be a string up to 255 chars."}, status.HTTP_400_BAD_REQUEST)
            try:
                val = validate_email_from_address(val)
            except ValueError as exc:
                return _no_store({"email_from": str(exc)}, status.HTTP_400_BAD_REQUEST)
            smtp_updates["EMAIL_FROM"] = (val, False)

        if "email_use_tls" in request.data:
            if not isinstance(request.data["email_use_tls"], bool):
                return _no_store({"email_use_tls": "Must be a boolean."}, status.HTTP_400_BAD_REQUEST)
            smtp_updates["EMAIL_USE_TLS"] = ("1" if request.data["email_use_tls"] else "0", False)

        if "email_use_ssl" in request.data:
            if not isinstance(request.data["email_use_ssl"], bool):
                return _no_store({"email_use_ssl": "Must be a boolean."}, status.HTTP_400_BAD_REQUEST)
            smtp_updates["EMAIL_USE_SSL"] = ("1" if request.data["email_use_ssl"] else "0", False)

        policy_data = {k: request.data[k] for k in policy_fields if k in request.data}
        policy_validated = None
        if policy_data:
            serializer = EmailNotificationSettingsSerializer(data=policy_data)
            serializer.is_valid(raise_exception=True)
            policy_validated = serializer.validated_data

        with transaction.atomic():
            for key, (val, is_enc) in smtp_updates.items():
                InstanceConfiguration.objects.update_or_create(
                    key=key,
                    defaults={"value": val, "category": "SMTP", "is_encrypted": is_enc},
                )
            if policy_validated is not None:
                row = EmailNotificationSettings.load()
                for field, val in policy_validated.items():
                    setattr(row, field, val)
                row.updated_by = request.user
                row.save()

        invalidate_email_notification_policy()
        return _no_store(email_notifications_admin_payload())


class InstanceSmtpTestV1Endpoint(SuperAdminBaseAPIView):
    """Send a test email using the configured SMTP server."""

    model = EmailNotificationSettings

    def post(self, request):
        if not check_test_email_rate_limit(request.user.id):
            return _no_store(
                {"error": "Too many test email attempts. Please wait a few minutes."},
                status.HTTP_429_TOO_MANY_REQUESTS,
            )

        receiver_email = sanitize_header_value(
            request.data.get("receiver_email", "") if isinstance(request.data, dict) else ""
        )
        if not receiver_email:
            return _no_store({"error": "receiver_email is required."}, status.HTTP_400_BAD_REQUEST)
        try:
            validate_email(receiver_email)
        except DjangoValidationError:
            return _no_store({"error": "Invalid receiver_email address."}, status.HTTP_400_BAD_REQUEST)

        (
            email_host,
            email_host_user,
            email_host_password,
            email_port,
            email_use_tls,
            email_use_ssl,
            email_from,
        ) = get_email_configuration()
        port = parse_smtp_port(email_port)
        if not (email_host or "").strip() or port is None:
            return _no_store({"error": "SMTP host and valid port must be configured first."}, status.HTTP_400_BAD_REQUEST)

        try:
            safe_host = validate_smtp_host(email_host)
        except ValueError as exc:
            return _no_store({"error": str(exc)}, status.HTTP_400_BAD_REQUEST)

        use_ssl = str(email_use_ssl) == "1"
        use_tls = str(email_use_tls) == "1" and not use_ssl

        try:
            connection = get_connection(
                host=safe_host,
                port=port,
                username=email_host_user or None,
                password=email_host_password or None,
                use_tls=use_tls,
                use_ssl=use_ssl,
                timeout=15,
            )
            msg = EmailMultiAlternatives(
                subject="Тестовое письмо от Gizmo (MCP)",
                body="Проверка настроек SMTP выполнена успешно.",
                from_email=sanitize_header_value(email_from),
                to=[receiver_email],
                connection=connection,
            )
            msg.send(fail_silently=False)
            return _no_store({"message": "Test email sent successfully."})
        except BadHeaderError:
            return _no_store({"error": "Invalid email header."}, status.HTTP_400_BAD_REQUEST)
        except SMTPAuthenticationError:
            return _no_store({"error": "Invalid SMTP credentials."}, status.HTTP_400_BAD_REQUEST)
        except (
            SMTPConnectError,
            SMTPSenderRefused,
            SMTPServerDisconnected,
            SMTPRecipientsRefused,
            TimeoutError,
            ConnectionError,
            Exception,
        ):
            return _no_store(
                {"error": "Could not send test email. Verify SMTP host, port, TLS/SSL mode, and credentials."},
                status.HTTP_400_BAD_REQUEST,
            )


class InstanceTelegramV1Endpoint(SuperAdminBaseAPIView):
    """Read and update Telegram bot configuration and instance notification policy."""

    model = TelegramSettings

    def get(self, request):
        return _no_store(telegram_admin_payload())

    @invalidate_cache(path="/api/instances/", user=False)
    def patch(self, request):
        payload, error = apply_telegram_settings_update(request.user, request.data)
        if error:
            return _no_store({"error": error}, status.HTTP_400_BAD_REQUEST)
        return _no_store(payload)


class InstanceTelegramVerifyV1Endpoint(SuperAdminBaseAPIView):
    """Verify configured (or supplied) Telegram bot token via getMe + getWebhookInfo."""

    model = TelegramSettings

    @invalidate_cache(path="/api/instances/", user=False)
    def post(self, request):
        candidate = (request.data.get("bot_token") or "").strip() if isinstance(request.data, dict) else ""
        using_saved = not bool(candidate)
        if candidate:
            if not is_valid_bot_token_format(candidate):
                return _no_store({"error": "Invalid Telegram bot token format."}, status.HTTP_400_BAD_REQUEST)
            client = TelegramBotClient(candidate)
        else:
            client = get_bot_client()
            if client is None:
                return _no_store({"error": "Telegram bot token is not configured."}, status.HTTP_400_BAD_REQUEST)

        try:
            me = client.get_me()
            wh = client.get_webhook_info()
        except TelegramAPIError as exc:
            return _no_store({"error": exc.description}, status.HTTP_400_BAD_REQUEST)

        if using_saved:
            row = TelegramSettings.load()
            row.bot_username = (me.get("username") or "").lstrip("@")[:128]
            row.bot_display_name = (me.get("first_name") or "")[:255]
            row.save(update_fields=["bot_username", "bot_display_name", "updated_at"])
            invalidate_telegram_policy()

        return _no_store(
            {
                "ok": True,
                "bot": {
                    "id": me.get("id"),
                    "username": me.get("username", ""),
                    "first_name": me.get("first_name", ""),
                },
                "webhook": {
                    "url": wh.get("url", ""),
                    "pending_update_count": wh.get("pending_update_count", 0),
                    "last_error_message": wh.get("last_error_message", ""),
                },
            }
        )


class InstanceTelegramWebhookV1Endpoint(SuperAdminBaseAPIView):
    """Register or delete the Telegram bot webhook."""

    model = TelegramSettings

    @invalidate_cache(path="/api/instances/", user=False)
    def post(self, request):
        row = TelegramSettings.load()
        client = get_bot_client()
        if client is None:
            return _no_store({"error": "Configure a Telegram bot token first."}, status.HTTP_400_BAD_REQUEST)

        requested_url = (request.data.get("webhook_url") or "").strip() if isinstance(request.data, dict) else ""
        target_url = requested_url or compute_default_webhook_url()
        try:
            validated_url = validate_webhook_url(target_url)
        except ValueError as exc:
            return _no_store({"error": str(exc)}, status.HTTP_400_BAD_REQUEST)

        secret = ensure_webhook_secret(row)
        try:
            client.set_webhook(url=validated_url, secret_token=secret, allowed_updates=["message"])
        except TelegramAPIError as exc:
            return _no_store({"error": exc.description}, status.HTTP_400_BAD_REQUEST)

        row.delivery_mode = TELEGRAM_DELIVERY_MODE_WEBHOOK
        row.webhook_url = validated_url
        row.webhook_registered_at = timezone.now()
        row.updated_by = request.user
        row.save(update_fields=["delivery_mode", "webhook_url", "webhook_registered_at", "updated_by", "updated_at"])
        invalidate_telegram_policy()
        return _no_store(telegram_admin_payload())

    @invalidate_cache(path="/api/instances/", user=False)
    def delete(self, request):
        row = TelegramSettings.load()
        client = get_bot_client()
        if client is not None:
            try:
                client.delete_webhook(drop_pending_updates=False)
            except TelegramAPIError as exc:
                return _no_store({"error": exc.description}, status.HTTP_400_BAD_REQUEST)
        row.webhook_registered_at = None
        row.webhook_url = ""
        row.updated_by = request.user
        row.save(update_fields=["webhook_registered_at", "webhook_url", "updated_by", "updated_at"])
        invalidate_telegram_policy()
        return _no_store(telegram_admin_payload())


class InstanceTelegramLinksV1Endpoint(SuperAdminBaseAPIView):
    """List or unlink Telegram accounts across the instance."""

    model = UserTelegramLink

    def get(self, request):
        links = UserTelegramLink.objects.select_related("user").order_by("-linked_at")[:500]
        return _no_store(
            [
                {
                    "id": str(link.id),
                    "user_id": str(link.user_id),
                    "user_display_name": link.user.display_name,
                    "user_email": link.user.email,
                    "telegram_user_id": link.telegram_user_id,
                    "telegram_username": link.telegram_username,
                    "is_active": link.is_active,
                    "linked_at": link.linked_at,
                    "last_notified_at": link.last_notified_at,
                    "last_error": link.last_error,
                }
                for link in links
            ]
        )

    def delete(self, request, pk):
        link = get_object_or_404(UserTelegramLink.objects.select_related("user"), pk=pk)
        unlink_user_telegram(link.user, notify_chat=True)
        return Response(status=status.HTTP_204_NO_CONTENT)


class InstanceMcpV1Endpoint(SuperAdminBaseAPIView):
    """Read and update instance-wide MCP policy."""

    model = McpSettings

    def get(self, request):
        return _no_store({"settings": get_mcp_policy()})

    def patch(self, request):
        serializer = McpSettingsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        row = McpSettings.load()
        old_rate = row.default_rate_limit
        for field, value in serializer.validated_data.items():
            setattr(row, field, value)
        row.updated_by = request.user
        row.save()
        if "default_rate_limit" in serializer.validated_data and row.default_rate_limit != old_rate:
            new_rate = row.default_rate_limit
            APIToken.objects.filter(source=API_TOKEN_SOURCE_OAUTH).update(allowed_rate_limit=new_rate)
            APIToken.objects.filter(source=API_TOKEN_SOURCE_MCP).filter(
                Q(allowed_rate_limit=old_rate) | Q(description="Created in the profile settings for an MCP client")
            ).update(allowed_rate_limit=new_rate)
        invalidate_mcp_policy()
        return _no_store({"settings": get_mcp_policy()})


class InstanceWorkspacesV1Endpoint(SuperAdminBaseAPIView):
    """Super admin management of all workspaces on the instance."""

    model = Workspace

    def get(self, request, pk=None):
        if pk is not None:
            ws = get_object_or_404(Workspace, pk=pk, deleted_at__isnull=True)
            return _no_store(serialize_workspace_settings(ws))
        query = (request.query_params.get("search") or "").strip()
        qs = Workspace.objects.filter(deleted_at__isnull=True).order_by("name")
        if query:
            qs = qs.filter(Q(name__icontains=query) | Q(slug__icontains=query))
        return _no_store([serialize_workspace_settings(ws) for ws in qs[:200]])

    def post(self, request):
        if not isinstance(request.data, dict):
            return _no_store({"error": "JSON object expected."}, status.HTTP_400_BAD_REQUEST)
        name = (request.data.get("name") or "").strip()
        slug = (request.data.get("slug") or "").strip().lower()
        organization_size = request.data.get("organization_size")
        tz = request.data.get("timezone") or "UTC"

        if not (1 <= len(name) <= 80):
            return _no_store({"name": "Workspace name must be 1..80 characters."}, status.HTTP_400_BAD_REQUEST)
        if not WORKSPACE_SLUG_RE.match(slug):
            return _no_store(
                {"slug": "Slug must be 2..48 lowercase letters, digits, '-' or '_'."},
                status.HTTP_400_BAD_REQUEST,
            )
        if Workspace.all_objects.filter(slug=slug).exists():
            return _no_store({"slug": "Workspace slug is already taken."}, status.HTTP_409_CONFLICT)
        if tz not in pytz.all_timezones_set:
            return _no_store({"timezone": "Invalid IANA timezone."}, status.HTTP_400_BAD_REQUEST)

        owner = request.user
        owner_id = request.data.get("owner_id")
        if owner_id:
            owner = get_object_or_404(User, pk=owner_id, is_active=True)

        workspace = Workspace.objects.create(
            name=name,
            slug=slug,
            owner=owner,
            organization_size=str(organization_size)[:20] if organization_size else None,
            timezone=tz,
        )
        WorkspaceMember.objects.get_or_create(
            workspace=workspace,
            member=owner,
            defaults={"role": 20, "is_active": True},
        )
        return _no_store(serialize_workspace_settings(workspace), status.HTTP_201_CREATED)

    def patch(self, request, pk):
        if not isinstance(request.data, dict):
            return _no_store({"error": "JSON object expected."}, status.HTTP_400_BAD_REQUEST)
        workspace = get_object_or_404(Workspace, pk=pk, deleted_at__isnull=True)
        allowed = {"name", "organization_size", "timezone"}
        unknown = set(request.data.keys()) - allowed
        if unknown:
            return _no_store({"error": f"Unsupported fields: {', '.join(sorted(unknown))}"}, status.HTTP_400_BAD_REQUEST)

        updated = []
        if "name" in request.data:
            name = request.data["name"]
            if not isinstance(name, str) or not (1 <= len(name.strip()) <= 80):
                return _no_store({"name": "Must be 1..80 characters."}, status.HTTP_400_BAD_REQUEST)
            workspace.name = name.strip()
            updated.append("name")
        if "organization_size" in request.data:
            org = request.data["organization_size"]
            if org is not None and (not isinstance(org, str) or len(org.strip()) > 20):
                return _no_store({"organization_size": "Must be up to 20 chars or null."}, status.HTTP_400_BAD_REQUEST)
            workspace.organization_size = org.strip() if isinstance(org, str) else None
            updated.append("organization_size")
        if "timezone" in request.data:
            tz = request.data["timezone"]
            if not isinstance(tz, str) or tz not in pytz.all_timezones_set:
                return _no_store({"timezone": "Invalid IANA timezone."}, status.HTTP_400_BAD_REQUEST)
            workspace.timezone = tz
            updated.append("timezone")

        if updated:
            workspace.save(update_fields=[*updated, "updated_at"])
        return _no_store(serialize_workspace_settings(workspace))

    def delete(self, request, pk):
        workspace = get_object_or_404(Workspace, pk=pk, deleted_at__isnull=True)
        workspace.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class InstanceWorkspaceMembersV1Endpoint(SuperAdminBaseAPIView):
    """Super admin management of members in any workspace."""

    model = WorkspaceMember

    def get(self, request, workspace_id):
        workspace = get_object_or_404(Workspace, pk=workspace_id, deleted_at__isnull=True)
        members = (
            WorkspaceMember.objects.filter(
                workspace=workspace, is_active=True, is_instance_admin_access=False
            )
            .select_related("member")
            .order_by("-role", "member__display_name")[:500]
        )
        return _no_store(
            [
                {
                    "id": str(m.id),
                    "member_id": str(m.member_id),
                    "display_name": m.member.display_name,
                    "email": m.member.email,
                    "role": m.role,
                    "is_active": m.is_active,
                }
                for m in members
            ]
        )

    def post(self, request, workspace_id):
        if not isinstance(request.data, dict):
            return _no_store({"error": "JSON object expected."}, status.HTTP_400_BAD_REQUEST)
        user_id = request.data.get("user_id")
        role = request.data.get("role", 15)
        if not isinstance(role, int) or isinstance(role, bool) or role not in ALLOWED_WORKSPACE_ROLES:
            return _no_store({"role": f"Role must be in {ALLOWED_WORKSPACE_ROLES}."}, status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            workspace = get_object_or_404(Workspace, pk=workspace_id, deleted_at__isnull=True)
            target_user = get_object_or_404(User, pk=user_id, is_active=True, is_bot=False)
            existing = (
                WorkspaceMember.objects.select_for_update()
                .filter(workspace=workspace, member=target_user, is_instance_admin_access=False)
                .first()
            )
            if existing is not None and existing.is_active and existing.role == 20 and role < 20:
                others = (
                    WorkspaceMember.objects.select_for_update()
                    .filter(
                        workspace=workspace,
                        role=20,
                        is_active=True,
                        is_instance_admin_access=False,
                        member__is_active=True,
                    )
                    .exclude(pk=existing.pk)
                    .count()
                )
                if others == 0:
                    return _no_store(
                        {"error": "Cannot demote the last active administrator of the workspace."},
                        status.HTTP_400_BAD_REQUEST,
                    )
            membership, created = WorkspaceMember.objects.update_or_create(
                workspace=workspace,
                member=target_user,
                defaults={"role": role, "is_active": True, "is_instance_admin_access": False},
            )
            if not created:
                cascade_workspace_member_role_change(workspace, target_user.id, role)

        return _no_store(
            {
                "id": str(membership.id),
                "member_id": str(membership.member_id),
                "display_name": target_user.display_name,
                "email": target_user.email,
                "role": membership.role,
                "is_active": membership.is_active,
            },
            status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    def patch(self, request, workspace_id, pk):
        role = request.data.get("role") if isinstance(request.data, dict) else None
        if not isinstance(role, int) or isinstance(role, bool) or role not in ALLOWED_WORKSPACE_ROLES:
            return _no_store({"role": f"Role must be in {ALLOWED_WORKSPACE_ROLES}."}, status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            workspace = get_object_or_404(Workspace, pk=workspace_id, deleted_at__isnull=True)
            membership = get_object_or_404(
                WorkspaceMember.objects.select_for_update(of=("self",)).select_related("member"),
                workspace=workspace,
                pk=pk,
                is_active=True,
                is_instance_admin_access=False,
                member__is_bot=False,
            )
            if membership.role == 20 and role < 20:
                others = (
                    WorkspaceMember.objects.select_for_update()
                    .filter(
                        workspace=workspace,
                        role=20,
                        is_active=True,
                        is_instance_admin_access=False,
                        member__is_active=True,
                    )
                    .exclude(pk=membership.pk)
                    .count()
                )
                if others == 0:
                    return _no_store({"error": "Cannot demote the last workspace admin."}, status.HTTP_400_BAD_REQUEST)
            membership.role = role
            membership.save(update_fields=["role", "updated_at"])
            cascade_workspace_member_role_change(workspace, membership.member_id, role)

        return _no_store(
            {
                "id": str(membership.id),
                "member_id": str(membership.member_id),
                "display_name": membership.member.display_name,
                "email": membership.member.email,
                "role": membership.role,
                "is_active": membership.is_active,
            }
        )

    def delete(self, request, workspace_id, pk):
        with transaction.atomic():
            workspace = get_object_or_404(Workspace, pk=workspace_id, deleted_at__isnull=True)
            membership = get_object_or_404(
                WorkspaceMember.objects.select_for_update(),
                workspace=workspace,
                pk=pk,
                is_active=True,
                is_instance_admin_access=False,
                member__is_bot=False,
            )
            if membership.role == 20:
                others = (
                    WorkspaceMember.objects.select_for_update()
                    .filter(
                        workspace=workspace,
                        role=20,
                        is_active=True,
                        is_instance_admin_access=False,
                        member__is_active=True,
                    )
                    .exclude(pk=membership.pk)
                    .count()
                )
                if others == 0:
                    return _no_store({"error": "Cannot remove the last workspace admin."}, status.HTTP_400_BAD_REQUEST)
            membership.is_active = False
            membership.save(update_fields=["is_active", "updated_at"])
            cascade_workspace_member_removal(workspace, membership.member_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class InstanceUsersV1Endpoint(SuperAdminBaseAPIView):
    """Super admin listing and safe status/name updates for instance users (never exposes passwords/tokens)."""

    model = User

    @staticmethod
    def _serialize_user(user: User, admin_roles: dict) -> dict:
        return {
            "id": str(user.id),
            "email": user.email,
            "display_name": user.display_name,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "is_active": bool(user.is_active),
            "is_bot": bool(user.is_bot),
            "is_email_verified": bool(user.is_email_verified),
            "user_timezone": user.user_timezone,
            "date_joined": user.date_joined,
            "last_active": user.last_active,
            "instance_admin_role": admin_roles.get(user.id),
        }

    def get(self, request, pk=None):
        instance = Instance.objects.first()
        admin_roles = (
            dict(InstanceAdmin.objects.filter(instance=instance).values_list("user_id", "role"))
            if instance
            else {}
        )
        if pk is not None:
            user = get_object_or_404(User, pk=pk)
            return _no_store(self._serialize_user(user, admin_roles))
        search = (request.query_params.get("search") or "").strip()
        qs = User.objects.filter(is_bot=False).order_by("-date_joined")
        if search:
            qs = qs.filter(
                Q(email__icontains=search)
                | Q(display_name__icontains=search)
                | Q(first_name__icontains=search)
                | Q(last_name__icontains=search)
            )
        return _no_store([self._serialize_user(u, admin_roles) for u in qs[:200]])

    def patch(self, request, pk):
        if not isinstance(request.data, dict):
            return _no_store({"error": "JSON object expected."}, status.HTTP_400_BAD_REQUEST)
        user = get_object_or_404(User, pk=pk, is_bot=False)
        allowed = {"display_name", "first_name", "last_name", "is_active"}
        unknown = set(request.data.keys()) - allowed
        if unknown:
            return _no_store({"error": f"Unsupported fields: {', '.join(sorted(unknown))}"}, status.HTTP_400_BAD_REQUEST)

        instance = Instance.objects.first()
        updated = []
        revoke_sessions = False

        if "is_active" in request.data:
            active_val = request.data["is_active"]
            if not isinstance(active_val, bool):
                return _no_store({"is_active": "Must be a boolean."}, status.HTTP_400_BAD_REQUEST)
            if not active_val:
                if user.id == request.user.id:
                    return _no_store({"error": "You cannot deactivate your own account via MCP."}, status.HTTP_400_BAD_REQUEST)
                if instance and InstanceAdmin.objects.filter(
                    instance=instance, user=user, role__gte=INSTANCE_SUPER_ADMIN_ROLE
                ).exists():
                    other_supers = (
                        InstanceAdmin.objects.filter(
                            instance=instance, role__gte=INSTANCE_SUPER_ADMIN_ROLE, user__is_active=True
                        )
                        .exclude(user=user)
                        .count()
                    )
                    if other_supers == 0:
                        return _no_store(
                            {"error": "Cannot deactivate the last active super administrator."},
                            status.HTTP_400_BAD_REQUEST,
                        )
                user.is_active = False
                user.is_banned = True
                user.banned_at = timezone.now()
                user.token_updated_at = timezone.now()
                updated.extend(["is_active", "is_banned", "banned_at", "token_updated_at"])
                revoke_sessions = True
            else:
                user.is_active = True
                user.is_banned = False
                user.banned_at = None
                updated.extend(["is_active", "is_banned", "banned_at"])

        for field in ("display_name", "first_name", "last_name"):
            if field in request.data:
                val = request.data[field]
                if not isinstance(val, str) or len(val.strip()) > 255:
                    return _no_store({field: "Must be a string up to 255 characters."}, status.HTTP_400_BAD_REQUEST)
                setattr(user, field, val.strip())
                updated.append(field)

        if updated:
            user.save(update_fields=[*dict.fromkeys(updated), "updated_at"])
            if revoke_sessions:
                Session.objects.filter(user_id=user.id).delete()
                APIToken.objects.filter(user=user, is_active=True).update(is_active=False)

        admin_roles = (
            dict(InstanceAdmin.objects.filter(instance=instance).values_list("user_id", "role"))
            if instance
            else {}
        )
        return _no_store(self._serialize_user(user, admin_roles))
