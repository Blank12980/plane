# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from .instance import InstanceEndpoint, SignUpScreenVisitedEndpoint


from .configuration import (
    EmailCredentialCheckEndpoint,
    InstanceConfigurationEndpoint,
    DisableEmailFeatureEndpoint,
)


from .admin import (
    InstanceAdminEndpoint,
    InstanceAdminSignInEndpoint,
    InstanceAdminSignUpEndpoint,
    InstanceAdminUserMeEndpoint,
    InstanceAdminSignOutEndpoint,
    InstanceAdminUserSessionEndpoint,
)


from .workspace import (
    InstanceWorkSpaceAvailabilityCheckEndpoint,
    InstanceWorkSpaceEndpoint,
    InstanceWorkspaceMemberEndpoint,
)


from .mailbox import (
    MailboxEndpoint,
    MailAliasEndpoint,
    MailConfigEndpoint,
)
from .user import InstanceUserEndpoint, InstanceUserPasswordEndpoint
from .mcp import McpSettingsEndpoint, McpTokensEndpoint, McpActivityEndpoint, McpOAuthConnectionsEndpoint
from .notifications import (
    EmailNotificationSettingsEndpoint,
    SmtpDeliveryLogsEndpoint,
    TelegramDeliveryLogsEndpoint,
    TelegramLinksEndpoint,
    TelegramSettingsEndpoint,
    TelegramVerifyEndpoint,
    TelegramWebhookManageEndpoint,
    TelegramWorkerSecretsEndpoint,
)
from .ai import (
    AIAPIKeysEndpoint,
    AIMediaAssetEndpoint,
    AIModelBenchmarkEndpoint,
    AIModelsEndpoint,
    AIOverviewEndpoint,
    AIProvidersEndpoint,
    AIRequestLogsEndpoint,
)
from .playground import (
    PlaygroundAiEndpoint,
    PlaygroundDiagnosticsEndpoint,
    PlaygroundSmtpEndpoint,
    PlaygroundTargetsEndpoint,
    PlaygroundTelegramEndpoint,
)
