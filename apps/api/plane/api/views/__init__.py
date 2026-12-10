# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from .project import (
    ProjectListCreateAPIEndpoint,
    ProjectDetailAPIEndpoint,
    ProjectArchiveUnarchiveAPIEndpoint,
    ProjectSummaryAPIEndpoint,
)

from .state import (
    StateListCreateAPIEndpoint,
    StateDetailAPIEndpoint,
)

from .issue import (
    WorkspaceIssueAPIEndpoint,
    IssueBulkUpdateAPIEndpoint,
    IssueListCreateAPIEndpoint,
    IssueDetailAPIEndpoint,
    LabelListCreateAPIEndpoint,
    LabelDetailAPIEndpoint,
    IssueLinkListCreateAPIEndpoint,
    IssueLinkDetailAPIEndpoint,
    IssueCommentListCreateAPIEndpoint,
    IssueCommentDetailAPIEndpoint,
    WorkspaceCommentListAPIEndpoint,
    IssueActivityListAPIEndpoint,
    IssueActivityDetailAPIEndpoint,
    IssueAttachmentListCreateAPIEndpoint,
    IssueAttachmentDetailAPIEndpoint,
    IssueSearchEndpoint,
)

from .cycle import (
    CycleListCreateAPIEndpoint,
    CycleDetailAPIEndpoint,
    CycleIssueListCreateAPIEndpoint,
    CycleIssueDetailAPIEndpoint,
    CycleIssueBulkRemoveAPIEndpoint,
    TransferCycleIssueAPIEndpoint,
    CycleArchiveUnarchiveAPIEndpoint,
)

from .module import (
    ModuleListCreateAPIEndpoint,
    ModuleDetailAPIEndpoint,
    ModuleIssueListCreateAPIEndpoint,
    ModuleIssueDetailAPIEndpoint,
    ModuleIssueBulkRemoveAPIEndpoint,
    ModuleArchiveUnarchiveAPIEndpoint,
)

from .member import ProjectMemberListCreateAPIEndpoint, ProjectMemberDetailAPIEndpoint, WorkspaceMemberAPIEndpoint

from .intake import (
    IntakeIssueListCreateAPIEndpoint,
    IntakeIssueDetailAPIEndpoint,
)

from .asset import UserAssetEndpoint, UserServerAssetEndpoint, GenericAssetEndpoint

from .user import (
    UserEndpoint,
    UserNotificationPreferencesV1Endpoint,
    UserNotificationScopesV1Endpoint,
    UserSettingsV1Endpoint,
    UserTelegramLinkV1Endpoint,
    UserTelegramTestV1Endpoint,
    UserTelegramV1Endpoint,
    UserTokenEndpoint,
    UserWorkspacesEndpoint,
)
from .workspace_admin import (
    WorkspaceMemberManageV1Endpoint,
    WorkspaceSettingsV1Endpoint,
    WorkspaceWebhookV1Endpoint,
)
from .instance_admin import (
    InstanceInfoV1Endpoint,
    InstanceMcpV1Endpoint,
    InstanceSmtpTestV1Endpoint,
    InstanceSmtpV1Endpoint,
    InstanceTelegramLinksV1Endpoint,
    InstanceTelegramV1Endpoint,
    InstanceTelegramVerifyV1Endpoint,
    InstanceTelegramWebhookV1Endpoint,
    InstanceUsersV1Endpoint,
    InstanceWorkspaceMembersV1Endpoint,
    InstanceWorkspacesV1Endpoint,
)

from .invite import WorkspaceInvitationsViewset

from .sticky import StickyViewSet

from .tag import WorkspaceTagAPIEndpoint, WorkItemTagAPIEndpoint

from .worklog import WorkItemWorkLogAPIEndpoint, TimeReportAPIEndpoint
from .time_budget import ProjectTimeBudgetAPIEndpoint, ModuleTimeBudgetAPIEndpoint
