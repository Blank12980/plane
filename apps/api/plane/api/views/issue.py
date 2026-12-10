# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
from datetime import datetime, time
import json
import uuid
import re

# Django imports
from django.core.serializers.json import DjangoJSONEncoder
from django.http import HttpResponseRedirect
from django.db import IntegrityError, transaction
from django.db.models import (
    Case,
    CharField,
    Exists,
    F,
    Func,
    Max,
    OuterRef,
    Prefetch,
    Q,
    Value,
    When,
    Subquery,
)
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.conf import settings

# Third party imports
from rest_framework import status
from rest_framework.exceptions import ParseError, PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

# drf-spectacular imports
from drf_spectacular.utils import (
    extend_schema,
    OpenApiResponse,
    OpenApiExample,
    OpenApiRequest,
)

# Module imports
from plane.api.serializers import (
    IssueAttachmentSerializer,
    IssueActivitySerializer,
    IssueCommentSerializer,
    WorkspaceIssueCommentSerializer,
    IssueLinkSerializer,
    IssueSerializer,
    LabelSerializer,
    IssueAttachmentUploadSerializer,
    IssueSearchSerializer,
    IssueCommentCreateSerializer,
    IssueLinkCreateSerializer,
    IssueLinkUpdateSerializer,
    LabelCreateUpdateSerializer,
)
from plane.api.serializers.issue import load_comment_mentions_map
from plane.app.permissions import (
    ProjectEntityPermission,
    ProjectLitePermission,
    ProjectMemberPermission,
)
from plane.bgtasks.issue_activities_task import issue_activity
from plane.utils.project_access import projects_for_user, is_workspace_admin, has_project_role
from plane.db.models import (
    Cycle,
    Issue,
    IssueActivity,
    IssueAssignee,
    IssueLabel,
    IssueTag,
    FileAsset,
    IssueComment,
    IssueLink,
    Label,
    Module,
    ModuleIssue,
    Project,
    ProjectMember,
    CycleIssue,
    State,
    StateGroup,
    Workspace,
    WorkspaceMember,
    WorkspaceTag,
)
from plane.utils.issue_dates import validate_issue_dates
from plane.utils.time_budget import check_linked_module_time_budgets
from plane.settings.storage import S3Storage
from plane.bgtasks.storage_metadata_task import get_asset_object_metadata
from .base import BaseAPIView
from plane.utils.host import base_host
from plane.bgtasks.webhook_task import model_activity
from plane.app.permissions import ROLE
from plane.utils.openapi import (
    work_item_docs,
    label_docs,
    issue_link_docs,
    issue_comment_docs,
    issue_activity_docs,
    issue_attachment_docs,
    WORKSPACE_SLUG_PARAMETER,
    PROJECT_IDENTIFIER_PARAMETER,
    ISSUE_IDENTIFIER_PARAMETER,
    PROJECT_ID_PARAMETER,
    ISSUE_ID_PARAMETER,
    LABEL_ID_PARAMETER,
    COMMENT_ID_PARAMETER,
    LINK_ID_PARAMETER,
    ATTACHMENT_ID_PARAMETER,
    ACTIVITY_ID_PARAMETER,
    PROJECT_ID_QUERY_PARAMETER,
    CURSOR_PARAMETER,
    PER_PAGE_PARAMETER,
    EXTERNAL_ID_PARAMETER,
    EXTERNAL_SOURCE_PARAMETER,
    ORDER_BY_PARAMETER,
    SEARCH_PARAMETER_REQUIRED,
    LIMIT_PARAMETER,
    WORKSPACE_SEARCH_PARAMETER,
    FIELDS_PARAMETER,
    EXPAND_PARAMETER,
    create_paginated_response,
    # Request Examples
    ISSUE_CREATE_EXAMPLE,
    ISSUE_UPDATE_EXAMPLE,
    ISSUE_UPSERT_EXAMPLE,
    LABEL_CREATE_EXAMPLE,
    LABEL_UPDATE_EXAMPLE,
    ISSUE_LINK_CREATE_EXAMPLE,
    ISSUE_LINK_UPDATE_EXAMPLE,
    ISSUE_COMMENT_CREATE_EXAMPLE,
    ISSUE_COMMENT_UPDATE_EXAMPLE,
    ISSUE_ATTACHMENT_UPLOAD_EXAMPLE,
    ATTACHMENT_UPLOAD_CONFIRM_EXAMPLE,
    # Response Examples
    ISSUE_EXAMPLE,
    LABEL_EXAMPLE,
    ISSUE_LINK_EXAMPLE,
    ISSUE_COMMENT_EXAMPLE,
    ISSUE_ATTACHMENT_EXAMPLE,
    ISSUE_ATTACHMENT_NOT_UPLOADED_EXAMPLE,
    ISSUE_SEARCH_EXAMPLE,
    WORK_ITEM_NOT_FOUND_RESPONSE,
    ISSUE_NOT_FOUND_RESPONSE,
    PROJECT_NOT_FOUND_RESPONSE,
    EXTERNAL_ID_EXISTS_RESPONSE,
    DELETED_RESPONSE,
    ADMIN_ONLY_RESPONSE,
    LABEL_NOT_FOUND_RESPONSE,
    LABEL_NAME_EXISTS_RESPONSE,
    INVALID_REQUEST_RESPONSE,
    LINK_NOT_FOUND_RESPONSE,
    COMMENT_NOT_FOUND_RESPONSE,
    ATTACHMENT_NOT_FOUND_RESPONSE,
    BAD_SEARCH_REQUEST_RESPONSE,
    UNAUTHORIZED_RESPONSE,
    FORBIDDEN_RESPONSE,
    WORKSPACE_NOT_FOUND_RESPONSE,
)
from plane.bgtasks.work_item_link_task import crawl_work_item_link_title


def _parse_uuid_list(raw_value, name, *, max_items=100):
    items = [item.strip() for item in str(raw_value).split(",") if item.strip()]
    if len(items) > max_items:
        raise ParseError(detail=f"Too many {name} values (max {max_items}).")
    parsed = []
    for item in items:
        try:
            parsed.append(str(uuid.UUID(item)))
        except ValueError:
            raise ParseError(detail=f"Invalid {name} UUID.")
    return list(dict.fromkeys(parsed))


def _parse_iso_datetime(raw_value, name, *, end_of_day=False):
    if not raw_value:
        return None
    value = str(raw_value).strip()
    dt = parse_datetime(value)
    if dt is not None:
        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt, timezone.get_current_timezone())
        return dt
    d = parse_date(value)
    if d is not None:
        return timezone.make_aware(
            datetime.combine(d, time.max if end_of_day else time.min),
            timezone.get_current_timezone(),
        )
    raise ParseError(detail=f"Invalid {name} value. Use ISO-8601 date or datetime.")


def _apply_comment_filters(queryset, request):
    actor_param = request.query_params.get("actor_id") or request.query_params.get("actor")
    if actor_param:
        actor_ids = _parse_uuid_list(actor_param, "actor_id", max_items=50)
        queryset = queryset.filter(actor_id__in=actor_ids)

    author = (request.query_params.get("author") or "").strip()
    if author:
        try:
            queryset = queryset.filter(actor_id=str(uuid.UUID(author)))
        except ValueError:
            queryset = queryset.filter(
                Q(actor__display_name__icontains=author)
                | Q(actor__first_name__icontains=author)
                | Q(actor__last_name__icontains=author)
                | Q(actor__email__icontains=author)
                | Q(actor__username__icontains=author)
            )

    search = (request.query_params.get("search") or "").strip()
    if search:
        queryset = queryset.filter(comment_stripped__icontains=search)

    access = (request.query_params.get("access") or "").strip().upper()
    if access:
        if access not in ("INTERNAL", "EXTERNAL"):
            raise ParseError(detail="Invalid access parameter.")
        queryset = queryset.filter(access=access)

    created_after = _parse_iso_datetime(request.query_params.get("created_after"), "created_after")
    if created_after is not None:
        queryset = queryset.filter(created_at__gte=created_after)

    created_before = _parse_iso_datetime(request.query_params.get("created_before"), "created_before", end_of_day=True)
    if created_before is not None:
        queryset = queryset.filter(created_at__lte=created_before)

    updated_after = _parse_iso_datetime(request.query_params.get("updated_after"), "updated_after")
    if updated_after is not None:
        queryset = queryset.filter(updated_at__gte=updated_after)

    return queryset


def _get_param(source, key):
    if hasattr(source, "GET"):
        return source.GET.get(key)
    if isinstance(source, dict):
        val = source.get(key)
        if isinstance(val, list):
            return ",".join(str(v) for v in val if v is not None)
        return val
    return None


def _prefetch_active_modules():
    return Prefetch(
        "issue_module",
        queryset=ModuleIssue.objects.filter(deleted_at__isnull=True).only("id", "issue_id", "module_id"),
        to_attr="_active_module_issues",
    )


ALLOWED_ISSUE_ORDER_FIELDS = {
    "created_at",
    "-created_at",
    "updated_at",
    "-updated_at",
    "sequence_id",
    "-sequence_id",
    "name",
    "-name",
    "start_date",
    "-start_date",
    "target_date",
    "-target_date",
    "deadline_at",
    "-deadline_at",
    "sort_order",
    "-sort_order",
}


def _apply_issue_ordering(queryset, order_by_param):
    priority_order = ["urgent", "high", "medium", "low", "none"]
    state_order = ["backlog", "unstarted", "started", "completed", "cancelled"]
    order_by = (order_by_param or "-created_at").strip()

    if order_by in ("priority", "-priority"):
        ordered = priority_order if order_by == "priority" else priority_order[::-1]
        return queryset.annotate(
            priority_order=Case(
                *[When(priority=p, then=Value(i)) for i, p in enumerate(ordered)],
                output_field=CharField(),
            )
        ).order_by("priority_order")

    if order_by in ("state__name", "state__group", "-state__name", "-state__group"):
        ordered = state_order if order_by in ("state__name", "state__group") else state_order[::-1]
        return queryset.annotate(
            state_order=Case(
                *[When(state__group=state_group, then=Value(i)) for i, state_group in enumerate(ordered)],
                default=Value(len(ordered)),
                output_field=CharField(),
            )
        ).order_by("state_order")

    if order_by in ("labels__name", "-labels__name", "assignees__first_name", "-assignees__first_name"):
        return queryset.annotate(
            max_values=Max(order_by[1:] if order_by.startswith("-") else order_by)
        ).order_by("-max_values" if order_by.startswith("-") else "max_values")

    if order_by in ALLOWED_ISSUE_ORDER_FIELDS:
        return queryset.order_by(order_by)

    raise ParseError(detail=f"Invalid order_by value: {order_by}")


def _apply_issue_filters(queryset, request):
    filtered = False
    state_param = _get_param(request, "state")
    if state_param:
        state_ids = _parse_uuid_list(state_param, "state", max_items=50)
        if state_ids:
            queryset = queryset.filter(state_id__in=state_ids)
            filtered = True

    state_group_param = _get_param(request, "state_group")
    if state_group_param:
        groups = [item.strip() for item in str(state_group_param).split(",") if item.strip()]
        if groups:
            queryset = queryset.filter(state__group__in=groups)
            filtered = True

    priority_param = _get_param(request, "priority")
    if priority_param:
        priorities = [item.strip() for item in str(priority_param).split(",") if item.strip()]
        if priorities:
            queryset = queryset.filter(priority__in=priorities)
            filtered = True

    assignee_param = _get_param(request, "assignee")
    if assignee_param:
        raw_assignee = str(assignee_param).strip()
        if raw_assignee.lower() == "none":
            queryset = queryset.filter(
                ~Exists(IssueAssignee.objects.filter(issue_id=OuterRef("id"), deleted_at__isnull=True))
            )
            filtered = True
        else:
            assignee_ids = _parse_uuid_list(raw_assignee, "assignee", max_items=50)
            if assignee_ids:
                queryset = queryset.filter(
                    Exists(
                        IssueAssignee.objects.filter(
                            issue_id=OuterRef("id"), assignee_id__in=assignee_ids, deleted_at__isnull=True
                        )
                    )
                )
                filtered = True

    label_param = _get_param(request, "label")
    if label_param:
        label_ids = _parse_uuid_list(label_param, "label", max_items=50)
        if label_ids:
            queryset = queryset.filter(
                Exists(
                    IssueLabel.objects.filter(
                        issue_id=OuterRef("id"), label_id__in=label_ids, deleted_at__isnull=True
                    )
                )
            )
            filtered = True

    module_param = _get_param(request, "module")
    if module_param:
        raw_module = str(module_param).strip()
        if raw_module.lower() == "none":
            queryset = queryset.filter(
                ~Exists(ModuleIssue.objects.filter(issue_id=OuterRef("id"), deleted_at__isnull=True))
            )
            filtered = True
        else:
            module_ids = _parse_uuid_list(raw_module, "module", max_items=50)
            if module_ids:
                queryset = queryset.filter(
                    Exists(
                        ModuleIssue.objects.filter(
                            issue_id=OuterRef("id"), module_id__in=module_ids, deleted_at__isnull=True
                        )
                    )
                )
                filtered = True

    cycle_param = _get_param(request, "cycle")
    if cycle_param:
        raw_cycle = str(cycle_param).strip()
        if raw_cycle.lower() == "none":
            queryset = queryset.filter(
                ~Exists(CycleIssue.objects.filter(issue_id=OuterRef("id"), deleted_at__isnull=True))
            )
            filtered = True
        else:
            cycle_ids = _parse_uuid_list(raw_cycle, "cycle", max_items=50)
            if cycle_ids:
                queryset = queryset.filter(
                    Exists(
                        CycleIssue.objects.filter(
                            issue_id=OuterRef("id"), cycle_id__in=cycle_ids, deleted_at__isnull=True
                        )
                    )
                )
                filtered = True

    tag_param = _get_param(request, "tag")
    if tag_param:
        tag_ids = _parse_uuid_list(tag_param, "tag", max_items=50)
        if tag_ids:
            queryset = queryset.filter(
                Exists(
                    IssueTag.objects.filter(
                        issue_id=OuterRef("id"), tag_id__in=tag_ids, deleted_at__isnull=True
                    )
                )
            )
            filtered = True

    parent_param = _get_param(request, "parent")
    if parent_param:
        raw_parent = str(parent_param).strip()
        if raw_parent.lower() == "none":
            queryset = queryset.filter(parent__isnull=True)
            filtered = True
        else:
            parent_ids = _parse_uuid_list(raw_parent, "parent", max_items=50)
            if parent_ids:
                queryset = queryset.filter(parent_id__in=parent_ids)
                filtered = True

    search_param = _get_param(request, "search")
    if search_param is not None and str(search_param).strip():
        search = str(search_param).strip()
        search_q = Q(name__icontains=search)
        if search.isdigit():
            search_q |= Q(sequence_id=int(search))
        else:
            key_match = re.match(r"^[A-Za-z0-9]{1,12}-(\d+)$", search)
            if key_match:
                search_q |= Q(sequence_id=int(key_match.group(1)))
        queryset = queryset.filter(search_q)
        filtered = True

    raw_has_comments = _get_param(request, "has_comments")
    if isinstance(raw_has_comments, bool):
        has_comments = "true" if raw_has_comments else "false"
    else:
        has_comments = (str(raw_has_comments) if raw_has_comments is not None else "").strip().lower()
    if has_comments in ("true", "1", "yes"):
        queryset = queryset.filter(
            Exists(IssueComment.objects.filter(issue_id=OuterRef("id"), deleted_at__isnull=True))
        )
        filtered = True
    elif has_comments in ("false", "0", "no"):
        queryset = queryset.filter(
            ~Exists(IssueComment.objects.filter(issue_id=OuterRef("id"), deleted_at__isnull=True))
        )
        filtered = True

    created_after = _parse_iso_datetime(_get_param(request, "created_after"), "created_after")
    if created_after is not None:
        queryset = queryset.filter(created_at__gte=created_after)
        filtered = True

    created_before = _parse_iso_datetime(_get_param(request, "created_before"), "created_before", end_of_day=True)
    if created_before is not None:
        queryset = queryset.filter(created_at__lte=created_before)
        filtered = True

    updated_after = _parse_iso_datetime(_get_param(request, "updated_after"), "updated_after")
    if updated_after is not None:
        queryset = queryset.filter(updated_at__gte=updated_after)
        filtered = True

    updated_before = _parse_iso_datetime(_get_param(request, "updated_before"), "updated_before", end_of_day=True)
    if updated_before is not None:
        queryset = queryset.filter(updated_at__lte=updated_before)
        filtered = True

    return queryset, filtered


def user_has_issue_permission(user_id, project_id, issue=None, allowed_roles=None, allow_creator=True):
    from plane.db.models import User

    user = User.objects.get(pk=user_id)
    project = Project.objects.get(pk=project_id)
    if is_workspace_admin(user, project.workspace.slug):
        return True
    if not projects_for_user(user, project.workspace.slug).filter(pk=project_id).exists():
        return False
    if allow_creator and issue is not None and user_id == issue.created_by_id:
        return True

    qs = ProjectMember.objects.filter(
        project_id=project_id,
        member_id=user_id,
        is_active=True,
    )
    if allowed_roles is not None:
        qs = qs.filter(role__in=allowed_roles)

    return qs.exists()


class WorkspaceIssueAPIEndpoint(BaseAPIView):
    """
    This viewset provides `retrieveByIssueId` on workspace level

    """

    model = Issue
    webhook_event = "issue"
    permission_classes = [ProjectEntityPermission]
    serializer_class = IssueSerializer
    use_read_replica = True

    @property
    def project_identifier(self):
        return self.kwargs.get("project_identifier", None)

    def get_queryset(self):
        return (
            Issue.issue_objects.annotate(
                sub_issues_count=Issue.issue_objects.filter(parent=OuterRef("id"))
                .order_by()
                .annotate(count=Func(F("id"), function="Count"))
                .values("count")
            )
            .filter(workspace__slug=self.kwargs.get("slug"))
            .filter(project__identifier=self.kwargs.get("project_identifier"))
            .select_related("project")
            .select_related("workspace")
            .select_related("state")
            .select_related("parent")
            .prefetch_related("assignees")
            .prefetch_related("labels")
            .order_by(self.kwargs.get("order_by", "-created_at"))
        ).distinct()

    @extend_schema(
        operation_id="get_workspace_work_item",
        summary="Retrieve work item by identifiers",
        description="Retrieve a specific work item using workspace slug, project identifier, and issue identifier.",
        tags=["Work Items"],
        parameters=[
            WORKSPACE_SLUG_PARAMETER,
            PROJECT_IDENTIFIER_PARAMETER,
            ISSUE_IDENTIFIER_PARAMETER,
        ],
        responses={
            200: OpenApiResponse(
                description="Work item details",
                response=IssueSerializer,
                examples=[ISSUE_EXAMPLE],
            ),
            404: WORK_ITEM_NOT_FOUND_RESPONSE,
        },
    )
    def get(self, request, slug, project_identifier=None, issue_identifier=None):
        """Retrieve work item by identifiers

        Retrieve a specific work item using workspace slug, project identifier, and issue identifier.
        This endpoint provides workspace-level access to work items.
        """
        if issue_identifier and project_identifier:
            issue = (
                Issue.issue_objects.annotate(
                    sub_issues_count=Issue.issue_objects.filter(parent=OuterRef("id"))
                    .order_by()
                    .annotate(count=Func(F("id"), function="Count"))
                    .values("count")
                )
                .annotate(
                    cycle_id=Subquery(
                        CycleIssue.objects.filter(issue=OuterRef("id"), deleted_at__isnull=True).values("cycle_id")[:1]
                    )
                )
                .annotate(
                    comment_count=IssueComment.objects.filter(issue=OuterRef("id"), deleted_at__isnull=True)
                    .order_by()
                    .annotate(count=Func(F("id"), function="Count"))
                    .values("count")
                )
                .prefetch_related(_prefetch_active_modules())
                .get(
                    workspace__slug=slug,
                    project__identifier=project_identifier,
                    sequence_id=issue_identifier,
                )
            )
            return Response(
                IssueSerializer(issue, fields=self.fields, expand=self.expand).data,
                status=status.HTTP_200_OK,
            )


class IssueListCreateAPIEndpoint(BaseAPIView):
    """
    This viewset provides `list` and `create` on issue level
    """

    model = Issue
    webhook_event = "issue"
    permission_classes = [ProjectEntityPermission]
    serializer_class = IssueSerializer
    use_read_replica = True

    def get_queryset(self):
        return (
            Issue.issue_objects.annotate(
                sub_issues_count=Issue.issue_objects.filter(parent=OuterRef("id"))
                .order_by()
                .annotate(count=Func(F("id"), function="Count"))
                .values("count")
            )
            .filter(project_id=self.kwargs.get("project_id"))
            .filter(workspace__slug=self.kwargs.get("slug"))
            .select_related("project")
            .select_related("workspace")
            .select_related("state")
            .select_related("parent")
            .prefetch_related("assignees")
            .prefetch_related("labels")
            .order_by(self.kwargs.get("order_by", "-created_at"))
        ).distinct()

    @work_item_docs(
        operation_id="list_work_items",
        summary="List work items",
        description="Retrieve a paginated list of all work items in a project. Supports filtering, ordering, and field selection through query parameters.",  # noqa: E501
        parameters=[
            CURSOR_PARAMETER,
            PER_PAGE_PARAMETER,
            EXTERNAL_ID_PARAMETER,
            EXTERNAL_SOURCE_PARAMETER,
            ORDER_BY_PARAMETER,
            FIELDS_PARAMETER,
            EXPAND_PARAMETER,
        ],
        responses={
            200: create_paginated_response(
                IssueSerializer,
                "PaginatedWorkItemResponse",
                "Paginated list of work items",
                "Paginated Work Items",
            ),
            400: INVALID_REQUEST_RESPONSE,
            404: PROJECT_NOT_FOUND_RESPONSE,
        },
    )
    def get(self, request, slug, project_id):
        """List work items

        Retrieve a paginated list of all work items in a project.
        Supports filtering, ordering, and field selection through query parameters.
        """

        external_id = request.GET.get("external_id")
        external_source = request.GET.get("external_source")

        if external_id and external_source:
            issue = Issue.objects.get(
                external_id=external_id,
                external_source=external_source,
                workspace__slug=slug,
                project_id=project_id,
            )
            return Response(
                IssueSerializer(issue, fields=self.fields, expand=self.expand).data,
                status=status.HTTP_200_OK,
            )

        order_by_param = request.GET.get("order_by", "-created_at")

        issue_queryset = (
            self.get_queryset()
            .annotate(
                cycle_id=Subquery(
                    CycleIssue.objects.filter(issue=OuterRef("id"), deleted_at__isnull=True).values("cycle_id")[:1]
                )
            )
            .annotate(
                link_count=IssueLink.objects.filter(issue=OuterRef("id"))
                .order_by()
                .annotate(count=Func(F("id"), function="Count"))
                .values("count")
            )
            .annotate(
                attachment_count=FileAsset.objects.filter(
                    issue_id=OuterRef("id"),
                    entity_type=FileAsset.EntityTypeContext.ISSUE_ATTACHMENT,
                )
                .order_by()
                .annotate(count=Func(F("id"), function="Count"))
                .values("count")
            )
            .annotate(
                comment_count=IssueComment.objects.filter(issue=OuterRef("id"), deleted_at__isnull=True)
                .order_by()
                .annotate(count=Func(F("id"), function="Count"))
                .values("count")
            )
            .prefetch_related(_prefetch_active_modules())
        )

        issue_queryset, is_filtered = _apply_issue_filters(issue_queryset, request)
        total_issue_queryset = (
            None if is_filtered else Issue.issue_objects.filter(project_id=project_id, workspace__slug=slug)
        )

        issue_queryset = _apply_issue_ordering(issue_queryset, order_by_param)

        return self.paginate(
            request=request,
            queryset=(issue_queryset),
            total_count_queryset=total_issue_queryset,
            on_results=lambda issues: IssueSerializer(issues, many=True, fields=self.fields, expand=self.expand).data,
        )

    @work_item_docs(
        operation_id="create_work_item",
        summary="Create work item",
        description="Create a new work item in the specified project with the provided details.",
        request=OpenApiRequest(
            request=IssueSerializer,
            examples=[ISSUE_CREATE_EXAMPLE],
        ),
        responses={
            201: OpenApiResponse(
                description="Work Item created successfully",
                response=IssueSerializer,
                examples=[ISSUE_EXAMPLE],
            ),
            400: INVALID_REQUEST_RESPONSE,
            404: PROJECT_NOT_FOUND_RESPONSE,
            409: EXTERNAL_ID_EXISTS_RESPONSE,
        },
    )
    def post(self, request, slug, project_id):
        """Create work item

        Create a new work item in the specified project with the provided details.
        Supports external ID tracking for integration purposes.
        """
        project = Project.objects.get(pk=project_id)

        serializer = IssueSerializer(
            data=request.data,
            context={
                "project_id": project_id,
                "workspace_id": project.workspace_id,
                "default_assignee_id": project.default_assignee_id,
            },
        )

        if serializer.is_valid():
            if (
                request.data.get("external_id")
                and request.data.get("external_source")
                and Issue.objects.filter(
                    project_id=project_id,
                    workspace__slug=slug,
                    external_source=request.data.get("external_source"),
                    external_id=request.data.get("external_id"),
                ).exists()
            ):
                issue = Issue.objects.filter(
                    workspace__slug=slug,
                    project_id=project_id,
                    external_id=request.data.get("external_id"),
                    external_source=request.data.get("external_source"),
                ).first()
                return Response(
                    {
                        "error": "Issue with the same external id and external source already exists",
                        "id": str(issue.id),
                    },
                    status=status.HTTP_409_CONFLICT,
                )

            serializer.save()
            # Refetch the issue
            issue = Issue.objects.filter(workspace__slug=slug, project_id=project_id, pk=serializer.data["id"]).first()
            issue.created_at = request.data.get("created_at", timezone.now())
            issue.created_by_id = request.data.get("created_by", request.user.id)
            issue.save(update_fields=["created_at", "created_by"])

            # Track the issue
            issue_activity.delay(
                type="issue.activity.created",
                requested_data=json.dumps(self.request.data, cls=DjangoJSONEncoder),
                actor_id=str(request.user.id),
                issue_id=str(serializer.data.get("id", None)),
                project_id=str(project_id),
                current_instance=None,
                epoch=int(timezone.now().timestamp()),
                notification=True,
                origin=base_host(request=request, is_app=True),
            )

            # Send the model activity
            model_activity.delay(
                model_name="issue",
                model_id=str(serializer.data["id"]),
                requested_data=request.data,
                current_instance=None,
                actor_id=request.user.id,
                slug=slug,
                origin=base_host(request=request, is_app=True),
            )
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class IssueDetailAPIEndpoint(BaseAPIView):
    """Issue Detail Endpoint"""

    model = Issue
    webhook_event = "issue"
    permission_classes = [ProjectEntityPermission]
    serializer_class = IssueSerializer
    use_read_replica = True

    def get_queryset(self):
        return (
            Issue.issue_objects.annotate(
                sub_issues_count=Issue.issue_objects.filter(parent=OuterRef("id"))
                .order_by()
                .annotate(count=Func(F("id"), function="Count"))
                .values("count")
            )
            .filter(project_id=self.kwargs.get("project_id"))
            .filter(workspace__slug=self.kwargs.get("slug"))
            .select_related("project")
            .select_related("workspace")
            .select_related("state")
            .select_related("parent")
            .prefetch_related("assignees")
            .prefetch_related("labels")
            .order_by(self.kwargs.get("order_by", "-created_at"))
        ).distinct()

    @work_item_docs(
        operation_id="retrieve_work_item",
        summary="Retrieve work item",
        description="Retrieve details of a specific work item.",
        parameters=[
            PROJECT_ID_PARAMETER,
            EXTERNAL_ID_PARAMETER,
            EXTERNAL_SOURCE_PARAMETER,
            ORDER_BY_PARAMETER,
            FIELDS_PARAMETER,
            EXPAND_PARAMETER,
        ],
        responses={
            200: OpenApiResponse(
                description="List of issues or issue details",
                response=IssueSerializer,
                examples=[ISSUE_EXAMPLE],
            ),
            400: INVALID_REQUEST_RESPONSE,
            404: WORK_ITEM_NOT_FOUND_RESPONSE,
        },
    )
    def get(self, request, slug, project_id, pk):
        """Retrieve work item

        Retrieve details of a specific work item.
        Supports filtering, ordering, and field selection through query parameters.
        """

        issue = (
            Issue.issue_objects.annotate(
                sub_issues_count=Issue.issue_objects.filter(parent=OuterRef("id"))
                .order_by()
                .annotate(count=Func(F("id"), function="Count"))
                .values("count")
            )
            .annotate(
                cycle_id=Subquery(
                    CycleIssue.objects.filter(issue=OuterRef("id"), deleted_at__isnull=True).values("cycle_id")[:1]
                )
            )
            .annotate(
                comment_count=IssueComment.objects.filter(issue=OuterRef("id"), deleted_at__isnull=True)
                .order_by()
                .annotate(count=Func(F("id"), function="Count"))
                .values("count")
            )
            .prefetch_related(_prefetch_active_modules())
            .get(workspace__slug=slug, project_id=project_id, pk=pk)
        )
        return Response(
            IssueSerializer(issue, fields=self.fields, expand=self.expand).data,
            status=status.HTTP_200_OK,
        )

    @work_item_docs(
        operation_id="put_work_item",
        summary="Update or create work item",
        description="Update an existing work item identified by external ID and source, or create a new one if it doesn't exist. Requires external_id and external_source parameters for identification.",  # noqa: E501
        request=OpenApiRequest(
            request=IssueSerializer,
            examples=[ISSUE_UPSERT_EXAMPLE],
        ),
        responses={
            200: OpenApiResponse(
                description="Work Item updated successfully",
                response=IssueSerializer,
                examples=[ISSUE_EXAMPLE],
            ),
            201: OpenApiResponse(
                description="Work Item created successfully",
                response=IssueSerializer,
                examples=[ISSUE_EXAMPLE],
            ),
            400: INVALID_REQUEST_RESPONSE,
            404: WORK_ITEM_NOT_FOUND_RESPONSE,
        },
    )
    def put(self, request, slug, project_id):
        """Update or create work item

        Update an existing work item identified by external ID and source, or create a new one if it doesn't exist.
        Requires external_id and external_source parameters for identification.
        """
        # Get the entities required for putting the issue, external_id and
        # external_source are must to identify the issue here
        project = Project.objects.get(pk=project_id)
        external_id = request.data.get("external_id")
        external_source = request.data.get("external_source")

        # If the external_id and source are present, we need to find the exact
        # issue that needs to be updated with the provided external_id and
        # external_source
        if external_id and external_source:
            try:
                issue = Issue.objects.get(
                    project_id=project_id,
                    workspace__slug=slug,
                    external_id=external_id,
                    external_source=external_source,
                )

                # Get the current instance of the issue in order to track
                # changes and dispatch the issue activity
                current_instance = json.dumps(IssueSerializer(issue).data, cls=DjangoJSONEncoder)

                # Get the requested data, encode it as django object and pass it
                # to serializer to validation
                requested_data = json.dumps(self.request.data, cls=DjangoJSONEncoder)
                serializer = IssueSerializer(
                    issue,
                    data=request.data,
                    context={
                        "project_id": project_id,
                        "workspace_id": project.workspace_id,
                    },
                    partial=True,
                )
                if serializer.is_valid():
                    # If the serializer is valid, save the issue and dispatch
                    # the update issue activity worker event.
                    serializer.save()
                    if "deadline_at" in request.data or "target_date" in request.data:
                        requested_data = json.dumps(
                            {
                                **request.data,
                                "target_date": serializer.data["target_date"],
                                "deadline_at": serializer.data["deadline_at"],
                            },
                            cls=DjangoJSONEncoder,
                        )
                    issue_activity.delay(
                        type="issue.activity.updated",
                        requested_data=requested_data,
                        actor_id=str(request.user.id),
                        issue_id=str(issue.id),
                        project_id=str(project_id),
                        current_instance=current_instance,
                        epoch=int(timezone.now().timestamp()),
                        notification=True,
                        origin=base_host(request=request, is_app=True),
                    )
                    # Send the model activity for webhook dispatch
                    model_activity.delay(
                        model_name="issue",
                        model_id=str(issue.id),
                        requested_data=request.data,
                        current_instance=current_instance,
                        actor_id=request.user.id,
                        slug=slug,
                        origin=base_host(request=request, is_app=True),
                    )
                    return Response(serializer.data, status=status.HTTP_200_OK)
                return Response(
                    # If the serializer is not valid, respond with 400 bad
                    # request
                    serializer.errors,
                    status=status.HTTP_400_BAD_REQUEST,
                )
            except Issue.DoesNotExist:
                # If the issue does not exist, a new record needs to be created
                # for the requested data.
                # Serialize the data with the context of the project and
                # workspace
                serializer = IssueSerializer(
                    data=request.data,
                    context={
                        "project_id": project_id,
                        "workspace_id": project.workspace_id,
                        "default_assignee_id": project.default_assignee_id,
                    },
                )

                # If the serializer is valid, save the issue and dispatch the
                # issue activity worker event as created
                if serializer.is_valid():
                    serializer.save()
                    # Refetch the issue
                    issue = Issue.objects.filter(
                        workspace__slug=slug,
                        project_id=project_id,
                        pk=serializer.data["id"],
                    ).first()

                    # If any of the created_at or created_by is present, update
                    # the issue with the provided data, else return with the
                    # default states given.
                    issue.created_at = request.data.get("created_at", timezone.now())
                    issue.created_by_id = request.data.get("created_by", request.user.id)
                    issue.save(update_fields=["created_at", "created_by"])

                    issue_activity.delay(
                        type="issue.activity.created",
                        requested_data=json.dumps(self.request.data, cls=DjangoJSONEncoder),
                        actor_id=str(request.user.id),
                        issue_id=str(serializer.data.get("id", None)),
                        project_id=str(project_id),
                        current_instance=None,
                        epoch=int(timezone.now().timestamp()),
                        notification=True,
                        origin=base_host(request=request, is_app=True),
                    )
                    # Send the model activity for webhook dispatch
                    model_activity.delay(
                        model_name="issue",
                        model_id=str(serializer.data["id"]),
                        requested_data=request.data,
                        current_instance=None,
                        actor_id=request.user.id,
                        slug=slug,
                        origin=base_host(request=request, is_app=True),
                    )
                    return Response(serializer.data, status=status.HTTP_201_CREATED)
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        else:
            return Response(
                {"error": "external_id and external_source are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

    @work_item_docs(
        operation_id="update_work_item",
        summary="Partially update work item",
        description="Partially update an existing work item with the provided fields. Supports external ID validation to prevent conflicts.",  # noqa: E501
        parameters=[
            PROJECT_ID_PARAMETER,
        ],
        request=OpenApiRequest(
            request=IssueSerializer,
            examples=[ISSUE_UPDATE_EXAMPLE],
        ),
        responses={
            200: OpenApiResponse(
                description="Work Item patched successfully",
                response=IssueSerializer,
                examples=[ISSUE_EXAMPLE],
            ),
            400: INVALID_REQUEST_RESPONSE,
            404: WORK_ITEM_NOT_FOUND_RESPONSE,
            409: EXTERNAL_ID_EXISTS_RESPONSE,
        },
    )
    def patch(self, request, slug, project_id, pk):
        """Update work item

        Partially update an existing work item with the provided fields.
        Supports external ID validation to prevent conflicts.
        """
        issue = Issue.objects.get(workspace__slug=slug, project_id=project_id, pk=pk)
        project = Project.objects.get(pk=project_id)
        current_instance = json.dumps(IssueSerializer(issue).data, cls=DjangoJSONEncoder)
        requested_data = json.dumps(self.request.data, cls=DjangoJSONEncoder)
        serializer = IssueSerializer(
            issue,
            data=request.data,
            context={"project_id": project_id, "workspace_id": project.workspace_id},
            partial=True,
        )
        if serializer.is_valid():
            if (
                request.data.get("external_id")
                and (issue.external_id != str(request.data.get("external_id")))
                and Issue.objects.filter(
                    project_id=project_id,
                    workspace__slug=slug,
                    external_source=request.data.get("external_source", issue.external_source),
                    external_id=request.data.get("external_id"),
                ).exists()
            ):
                return Response(
                    {
                        "error": "Issue with the same external id and external source already exists",
                        "id": str(issue.id),
                    },
                    status=status.HTTP_409_CONFLICT,
                )

            serializer.save()
            issue_activity.delay(
                type="issue.activity.updated",
                requested_data=requested_data,
                actor_id=str(request.user.id),
                issue_id=str(pk),
                project_id=str(project_id),
                current_instance=current_instance,
                epoch=int(timezone.now().timestamp()),
            )
            # Send the model activity for webhook dispatch
            model_activity.delay(
                model_name="issue",
                model_id=str(pk),
                requested_data=request.data,
                current_instance=current_instance,
                actor_id=request.user.id,
                slug=slug,
                origin=base_host(request=request, is_app=True),
            )
            return Response(serializer.data, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @work_item_docs(
        operation_id="delete_work_item",
        summary="Delete work item",
        description="Permanently delete an existing work item from the project. Only admins or the item creator can perform this action.",  # noqa: E501
        parameters=[
            PROJECT_ID_PARAMETER,
        ],
        responses={
            204: DELETED_RESPONSE,
            403: ADMIN_ONLY_RESPONSE,
            404: WORK_ITEM_NOT_FOUND_RESPONSE,
        },
    )
    def delete(self, request, slug, project_id, pk):
        """Delete work item

        Permanently delete an existing work item from the project.
        Only admins or the item creator can perform this action.
        """
        issue = Issue.objects.get(workspace__slug=slug, project_id=project_id, pk=pk)
        if issue.created_by_id != request.user.id and (
            not ProjectMember.objects.filter(
                workspace__slug=slug,
                member=request.user,
                role=20,
                project_id=project_id,
                is_active=True,
            ).exists()
        ):
            return Response(
                {"error": "Only admin or creator can delete the work item"},
                status=status.HTTP_403_FORBIDDEN,
            )
        current_instance = json.dumps(IssueSerializer(issue).data, cls=DjangoJSONEncoder)
        issue.delete()
        issue_activity.delay(
            type="issue.activity.deleted",
            requested_data=json.dumps({"issue_id": str(pk)}),
            actor_id=str(request.user.id),
            issue_id=str(pk),
            project_id=str(project_id),
            current_instance=current_instance,
            epoch=int(timezone.now().timestamp()),
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


MAX_BULK_UPDATE_ISSUES = 500
BULK_UPDATE_ALLOWED_FIELDS = frozenset(
    {
        "state",
        "priority",
        "assignees",
        "add_assignees",
        "remove_assignees",
        "labels",
        "add_labels",
        "remove_labels",
        "tag_ids",
        "add_tag_ids",
        "remove_tag_ids",
        "add_module_ids",
        "remove_module_ids",
        "cycle_id",
        "start_date",
        "target_date",
        "deadline_at",
        "parent",
    }
)
BULK_FILTER_ALLOWED_FIELDS = frozenset(
    {
        "module",
        "cycle",
        "state",
        "state_group",
        "priority",
        "assignee",
        "label",
        "tag",
        "parent",
        "search",
        "has_comments",
        "created_after",
        "created_before",
        "updated_after",
        "updated_before",
    }
)
ALLOWED_PRIORITIES = frozenset({"urgent", "high", "medium", "low", "none"})


class IssueBulkUpdateAPIEndpoint(BaseAPIView):
    """Safely bulk-update up to 500 work items in one project by explicit IDs or server-side filter."""

    model = Issue
    permission_classes = [ProjectEntityPermission]
    token_scopes = {"POST": "issues:write"}

    @staticmethod
    def _parse_uuid_set(raw_value, field_name, *, max_items=100):
        if not isinstance(raw_value, list):
            raise ParseError(detail=f"{field_name} must be a list of UUIDs.")
        if len(raw_value) > max_items:
            raise ParseError(detail=f"Too many {field_name} values (max {max_items}).")
        out = []
        for item in raw_value:
            try:
                out.append(str(uuid.UUID(str(item))))
            except (ValueError, TypeError):
                raise ParseError(detail=f"Invalid UUID in {field_name}.")
        return list(dict.fromkeys(out))

    @staticmethod
    def _parse_optional_uuid(raw_value, field_name):
        if raw_value is None:
            return None
        try:
            return str(uuid.UUID(str(raw_value)))
        except (ValueError, TypeError):
            raise ParseError(detail=f"Invalid UUID for {field_name}.")

    @staticmethod
    def _parse_optional_date(raw_value, field_name):
        if raw_value is None:
            return None
        if not isinstance(raw_value, str) or not raw_value.strip():
            raise ParseError(detail=f"Invalid {field_name}. Expected YYYY-MM-DD or null.")
        parsed = parse_date(raw_value.strip())
        if parsed is None:
            raise ParseError(detail=f"Invalid {field_name}. Expected YYYY-MM-DD or null.")
        return parsed

    @staticmethod
    def _parse_optional_datetime(raw_value, field_name):
        if raw_value is None:
            return None
        if not isinstance(raw_value, str) or not raw_value.strip():
            raise ParseError(detail=f"Invalid {field_name}. Expected ISO-8601 datetime or null.")
        parsed = parse_datetime(raw_value.strip())
        if parsed is None:
            raise ParseError(detail=f"Invalid {field_name}. Expected ISO-8601 datetime or null.")
        if timezone.is_naive(parsed):
            parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
        return parsed

    def post(self, request, slug, project_id):
        if not isinstance(request.data, dict):
            return Response({"error": "JSON object expected."}, status=status.HTTP_400_BAD_REQUEST)

        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        if project is None:
            return Response({"error": "Project not found."}, status=status.HTTP_404_NOT_FOUND)

        updates = request.data.get("updates")
        if not isinstance(updates, dict) or not updates:
            return Response({"error": "updates must be a non-empty JSON object."}, status=status.HTTP_400_BAD_REQUEST)

        unknown_updates = sorted(set(updates.keys()) - BULK_UPDATE_ALLOWED_FIELDS)
        if unknown_updates:
            return Response(
                {"error": f"Unsupported update fields: {', '.join(unknown_updates)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        for replace_key, add_key, remove_key in (
            ("assignees", "add_assignees", "remove_assignees"),
            ("labels", "add_labels", "remove_labels"),
            ("tag_ids", "add_tag_ids", "remove_tag_ids"),
        ):
            if replace_key in updates and (add_key in updates or remove_key in updates):
                return Response(
                    {"error": f"Cannot combine '{replace_key}' with '{add_key}' or '{remove_key}'."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Defense-in-depth secondary token scope checks
        api_token = getattr(request, "api_token", None)
        if api_token is not None and api_token.scopes:
            for keys, scope in (
                (("tag_ids", "add_tag_ids", "remove_tag_ids"), "tags:write"),
                (("add_module_ids", "remove_module_ids"), "modules:write"),
                (("cycle_id",), "cycles:write"),
            ):
                if any(k in updates for k in keys) and not api_token.has_scope(scope):
                    return Response(
                        {"detail": f"This API token is missing the '{scope}' scope."},
                        status=status.HTTP_403_FORBIDDEN,
                    )

        has_issue_ids = "issue_ids" in request.data and request.data["issue_ids"] is not None
        has_filter = "filter" in request.data and request.data["filter"] is not None
        if has_issue_ids == has_filter:
            return Response(
                {"error": "Provide exactly one of 'issue_ids' or 'filter'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        dry_run = bool(request.data.get("dry_run", False))
        expected_count = request.data.get("expected_count")
        if expected_count is not None:
            if not isinstance(expected_count, int) or isinstance(expected_count, bool) or expected_count < 0:
                return Response(
                    {"error": "expected_count must be a non-negative integer."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        requested_issue_ids = None
        filter_dict = None
        if has_issue_ids:
            raw_ids = request.data["issue_ids"]
            if not isinstance(raw_ids, list) or not raw_ids:
                return Response({"error": "issue_ids must be a non-empty list."}, status=status.HTTP_400_BAD_REQUEST)
            requested_issue_ids = self._parse_uuid_set(raw_ids, "issue_ids", max_items=MAX_BULK_UPDATE_ISSUES)
        else:
            raw_filter = request.data["filter"]
            if not isinstance(raw_filter, dict):
                return Response({"error": "filter must be a JSON object."}, status=status.HTTP_400_BAD_REQUEST)
            unknown_filters = sorted(set(raw_filter.keys()) - BULK_FILTER_ALLOWED_FIELDS)
            if unknown_filters:
                return Response(
                    {"error": f"Unsupported filter fields: {', '.join(unknown_filters)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            non_empty = {
                k: v
                for k, v in raw_filter.items()
                if v is not None and v != "" and (not isinstance(v, list) or len(v) > 0)
            }
            if not non_empty:
                return Response(
                    {"error": "filter must include at least one non-empty selector."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            filter_dict = non_empty

        # Validate update values upfront (zero N+1)
        target_state = None
        if "state" in updates:
            state_id = self._parse_optional_uuid(updates["state"], "state")
            if state_id is None:
                return Response({"error": "state cannot be null."}, status=status.HTTP_400_BAD_REQUEST)
            target_state = State.objects.filter(project_id=project_id, pk=state_id).first()
            if target_state is None:
                return Response({"error": "State does not belong to this project."}, status=status.HTTP_400_BAD_REQUEST)

        if "priority" in updates and updates["priority"] not in ALLOWED_PRIORITIES:
            return Response(
                {"error": f"Invalid priority. Allowed: {', '.join(sorted(ALLOWED_PRIORITIES))}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        assignees_replace = (
            self._parse_uuid_set(updates["assignees"], "assignees", max_items=50) if "assignees" in updates else None
        )
        assignees_add = (
            self._parse_uuid_set(updates["add_assignees"], "add_assignees", max_items=50)
            if "add_assignees" in updates
            else None
        )
        assignees_remove = (
            self._parse_uuid_set(updates["remove_assignees"], "remove_assignees", max_items=50)
            if "remove_assignees" in updates
            else None
        )
        member_ids_to_check = set(assignees_replace or []) | set(assignees_add or [])
        if member_ids_to_check:
            valid_members = {
                str(uid)
                for uid in ProjectMember.objects.filter(
                    project_id=project_id, is_active=True, role__gte=15, member_id__in=member_ids_to_check
                ).values_list("member_id", flat=True)
            }
            invalid_members = sorted(member_ids_to_check - valid_members)
            if invalid_members:
                return Response(
                    {"error": f"Invalid or non-member assignees for this project: {', '.join(invalid_members)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        labels_replace = (
            self._parse_uuid_set(updates["labels"], "labels", max_items=50) if "labels" in updates else None
        )
        labels_add = (
            self._parse_uuid_set(updates["add_labels"], "add_labels", max_items=50)
            if "add_labels" in updates
            else None
        )
        labels_remove = (
            self._parse_uuid_set(updates["remove_labels"], "remove_labels", max_items=50)
            if "remove_labels" in updates
            else None
        )
        label_ids_to_check = set(labels_replace or []) | set(labels_add or [])
        if label_ids_to_check:
            valid_labels = {
                str(lid)
                for lid in Label.objects.filter(project_id=project_id, id__in=label_ids_to_check).values_list(
                    "id", flat=True
                )
            }
            invalid_labels = sorted(label_ids_to_check - valid_labels)
            if invalid_labels:
                return Response(
                    {"error": f"Labels do not belong to this project: {', '.join(invalid_labels)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        tags_replace = (
            self._parse_uuid_set(updates["tag_ids"], "tag_ids", max_items=50) if "tag_ids" in updates else None
        )
        tags_add = (
            self._parse_uuid_set(updates["add_tag_ids"], "add_tag_ids", max_items=50)
            if "add_tag_ids" in updates
            else None
        )
        tags_remove = (
            self._parse_uuid_set(updates["remove_tag_ids"], "remove_tag_ids", max_items=50)
            if "remove_tag_ids" in updates
            else None
        )
        tag_ids_to_check = set(tags_replace or []) | set(tags_add or [])
        if tag_ids_to_check:
            valid_tags = {
                str(tid)
                for tid in WorkspaceTag.objects.filter(
                    workspace_id=project.workspace_id, pk__in=tag_ids_to_check
                ).values_list("pk", flat=True)
            }
            invalid_tags = sorted(tag_ids_to_check - valid_tags)
            if invalid_tags:
                return Response(
                    {"error": f"Tags do not belong to this workspace: {', '.join(invalid_tags)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        modules_add = (
            self._parse_uuid_set(updates["add_module_ids"], "add_module_ids", max_items=50)
            if "add_module_ids" in updates
            else None
        )
        modules_remove = (
            self._parse_uuid_set(updates["remove_module_ids"], "remove_module_ids", max_items=50)
            if "remove_module_ids" in updates
            else None
        )
        module_ids_to_check = set(modules_add or []) | set(modules_remove or [])
        if module_ids_to_check:
            valid_modules = {
                str(mid)
                for mid in Module.objects.filter(
                    project_id=project_id,
                    workspace_id=project.workspace_id,
                    archived_at__isnull=True,
                    pk__in=module_ids_to_check,
                ).values_list("pk", flat=True)
            }
            invalid_modules = sorted(module_ids_to_check - valid_modules)
            if invalid_modules:
                return Response(
                    {"error": f"Modules not found or archived in this project: {', '.join(invalid_modules)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        has_cycle_update = "cycle_id" in updates
        target_cycle = None
        target_cycle_id = None
        if has_cycle_update:
            target_cycle_id = self._parse_optional_uuid(updates["cycle_id"], "cycle_id")
            if target_cycle_id is not None:
                target_cycle = Cycle.objects.filter(
                    project_id=project_id,
                    workspace_id=project.workspace_id,
                    archived_at__isnull=True,
                    pk=target_cycle_id,
                ).first()
                if target_cycle is None:
                    return Response(
                        {"error": "Cycle not found or archived in this project."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if target_cycle.end_date is not None and target_cycle.end_date < timezone.now():
                    return Response(
                        {"error": "The target cycle has already been completed."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

        has_parent_update = "parent" in updates
        target_parent_id = None
        if has_parent_update:
            target_parent_id = self._parse_optional_uuid(updates["parent"], "parent")
            if target_parent_id is not None and not Issue.issue_objects.filter(
                project_id=project_id, workspace_id=project.workspace_id, pk=target_parent_id
            ).exists():
                return Response(
                    {"error": "Parent work item does not belong to this project."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        has_start_date = "start_date" in updates
        has_target_date = "target_date" in updates
        has_deadline_at = "deadline_at" in updates
        parsed_start_date = self._parse_optional_date(updates["start_date"], "start_date") if has_start_date else None
        parsed_target_date = (
            self._parse_optional_date(updates["target_date"], "target_date") if has_target_date else None
        )
        parsed_deadline_at = (
            self._parse_optional_datetime(updates["deadline_at"], "deadline_at") if has_deadline_at else None
        )

        # Resolve target issues
        base_qs = Issue.issue_objects.filter(workspace__slug=slug, project_id=project_id)
        not_found_ids = []
        if requested_issue_ids is not None:
            issues = list(base_qs.filter(pk__in=requested_issue_ids).order_by("sequence_id"))
            found_set = {str(issue.id) for issue in issues}
            not_found_ids = [iid for iid in requested_issue_ids if iid not in found_set]
        else:
            filtered_qs, _ = _apply_issue_filters(base_qs, filter_dict)
            total_matched = filtered_qs.count()
            if total_matched > MAX_BULK_UPDATE_ISSUES:
                return Response(
                    {
                        "error": (
                            f"Filter matched {total_matched} work items, which exceeds the per-call limit of "
                            f"{MAX_BULK_UPDATE_ISSUES}. Narrow your filter or batch explicit issue_ids."
                        ),
                        "matched_count": total_matched,
                        "limit": MAX_BULK_UPDATE_ISSUES,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            issues = list(filtered_qs.order_by("sequence_id"))

        matched_ids = [issue.id for issue in issues]
        if has_parent_update and target_parent_id is not None and any(str(i.id) == target_parent_id for i in issues):
            return Response(
                {"error": "A work item cannot be its own parent."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if expected_count is not None and len(issues) != expected_count:
            return Response(
                {
                    "error": (
                        f"Matched count mismatch: expected {expected_count}, "
                        f"matched {len(issues)} (no items were updated)."
                    ),
                    "expected_count": expected_count,
                    "matched_count": len(issues),
                },
                status=status.HTTP_409_CONFLICT,
            )

        # Validate date consistency across every matched issue before touching anything
        per_issue_dates = {}
        if has_start_date or has_target_date or has_deadline_at:
            date_errors = []
            for issue in issues:
                date_payload = {}
                if has_start_date:
                    date_payload["start_date"] = parsed_start_date
                if has_target_date:
                    date_payload["target_date"] = parsed_target_date
                if has_deadline_at:
                    date_payload["deadline_at"] = parsed_deadline_at
                try:
                    per_issue_dates[issue.id] = validate_issue_dates(date_payload, issue)
                except Exception as exc:
                    date_errors.append(f"{project.identifier}-{issue.sequence_id}: {exc}")
            if date_errors:
                return Response(
                    {"error": f"Date validation failed: {'; '.join(date_errors[:10])}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        if dry_run:
            assignee_map: dict[str, list[str]] = {}
            label_map: dict[str, list[str]] = {}
            if issues:
                for iid, aid in IssueAssignee.objects.filter(
                    issue_id__in=matched_ids, deleted_at__isnull=True
                ).values_list("issue_id", "assignee_id"):
                    assignee_map.setdefault(str(iid), []).append(str(aid))
                for iid, lid in IssueLabel.objects.filter(
                    issue_id__in=matched_ids, deleted_at__isnull=True
                ).values_list("issue_id", "label_id"):
                    label_map.setdefault(str(iid), []).append(str(lid))
            preview = [
                {
                    "id": str(issue.id),
                    "key": f"{project.identifier}-{issue.sequence_id}",
                    "name": issue.name,
                    "state": str(issue.state_id) if issue.state_id else None,
                    "priority": issue.priority,
                    "assignees": assignee_map.get(str(issue.id), []),
                    "labels": label_map.get(str(issue.id), []),
                }
                for issue in issues[:25]
            ]
            return Response(
                {
                    "dry_run": True,
                    "matched_count": len(issues),
                    "not_found_ids": not_found_ids,
                    "preview": preview,
                    "updates_keys": sorted(updates.keys()),
                },
                status=status.HTTP_200_OK,
            )

        if not issues:
            return Response(
                {
                    "dry_run": False,
                    "matched_count": 0,
                    "updated_count": 0,
                    "not_found_ids": not_found_ids,
                    "updated_ids": [],
                    "updated_keys": [],
                },
                status=status.HTTP_200_OK,
            )

        # Snapshot pre-update state for activity tracking
        old_assignees_by_issue: dict[uuid.UUID, list[str]] = {}
        old_labels_by_issue: dict[uuid.UUID, list[str]] = {}
        for iid, aid in IssueAssignee.objects.filter(issue_id__in=matched_ids, deleted_at__isnull=True).values_list(
            "issue_id", "assignee_id"
        ):
            old_assignees_by_issue.setdefault(iid, []).append(str(aid))
        for iid, lid in IssueLabel.objects.filter(issue_id__in=matched_ids, deleted_at__isnull=True).values_list(
            "issue_id", "label_id"
        ):
            old_labels_by_issue.setdefault(iid, []).append(str(lid))

        snapshots = {
            issue.id: {
                "state": str(issue.state_id) if issue.state_id else None,
                "priority": issue.priority,
                "start_date": str(issue.start_date) if issue.start_date else None,
                "target_date": str(issue.target_date) if issue.target_date else None,
                "deadline_at": issue.deadline_at.isoformat() if issue.deadline_at else None,
                "parent": str(issue.parent_id) if issue.parent_id else None,
                "assignees": old_assignees_by_issue.get(issue.id, []),
                "labels": old_labels_by_issue.get(issue.id, []),
            }
            for issue in issues
        }

        now = timezone.now()
        epoch = int(now.timestamp())
        scalar_fields = {"updated_at", "updated_by_id"}
        if target_state is not None:
            scalar_fields.update({"state_id", "completed_at"})
        if "priority" in updates:
            scalar_fields.add("priority")
        if has_parent_update:
            scalar_fields.add("parent_id")
        if has_start_date or has_target_date or has_deadline_at:
            scalar_fields.update({"start_date", "target_date", "deadline_at"})

        module_adds_created: list[tuple[str, str]] = []
        module_removes_done: list[tuple[str, str]] = []
        removed_module_names: dict[str, str] = {}
        cycle_created_records: list[CycleIssue] = []
        cycle_updated_activity: list[dict[str, str]] = []
        cycle_deleted_entries: list[tuple[str, str, list[str]]] = []

        with transaction.atomic():
            for issue in issues:
                issue.updated_at = now
                issue.updated_by_id = request.user.id
                if target_state is not None:
                    issue.state_id = target_state.id
                    issue.completed_at = now if target_state.group == "completed" else None
                if "priority" in updates:
                    issue.priority = updates["priority"]
                if has_parent_update:
                    issue.parent_id = target_parent_id
                if issue.id in per_issue_dates:
                    dp = per_issue_dates[issue.id]
                    if "start_date" in dp:
                        issue.start_date = dp["start_date"]
                    if "target_date" in dp:
                        issue.target_date = dp["target_date"]
                    if "deadline_at" in dp:
                        issue.deadline_at = dp["deadline_at"]

            Issue.objects.bulk_update(issues, sorted(scalar_fields), batch_size=100)

            # Assignees
            new_assignees_by_issue: dict[uuid.UUID, list[str]] = {}
            if assignees_replace is not None:
                target_set = set(assignees_replace)
                IssueAssignee.objects.filter(issue_id__in=matched_ids).exclude(assignee_id__in=target_set).delete()
                existing_pairs = {
                    (iid, str(aid))
                    for iid, aid in IssueAssignee.objects.filter(
                        issue_id__in=matched_ids, assignee_id__in=target_set, deleted_at__isnull=True
                    ).values_list("issue_id", "assignee_id")
                }
                to_create = [
                    IssueAssignee(
                        assignee_id=aid,
                        issue_id=issue.id,
                        project_id=project_id,
                        workspace_id=project.workspace_id,
                        created_by_id=issue.created_by_id or request.user.id,
                        updated_by_id=request.user.id,
                    )
                    for issue in issues
                    for aid in assignees_replace
                    if (issue.id, aid) not in existing_pairs
                ]
                if to_create:
                    IssueAssignee.objects.bulk_create(to_create, batch_size=100, ignore_conflicts=True)
                for issue in issues:
                    new_assignees_by_issue[issue.id] = list(assignees_replace)
            elif assignees_add is not None or assignees_remove is not None:
                if assignees_remove:
                    IssueAssignee.objects.filter(issue_id__in=matched_ids, assignee_id__in=assignees_remove).delete()
                if assignees_add:
                    existing_pairs = {
                        (iid, str(aid))
                        for iid, aid in IssueAssignee.objects.filter(
                            issue_id__in=matched_ids, assignee_id__in=assignees_add, deleted_at__isnull=True
                        ).values_list("issue_id", "assignee_id")
                    }
                    to_create = [
                        IssueAssignee(
                            assignee_id=aid,
                            issue_id=issue.id,
                            project_id=project_id,
                            workspace_id=project.workspace_id,
                            created_by_id=issue.created_by_id or request.user.id,
                            updated_by_id=request.user.id,
                        )
                        for issue in issues
                        for aid in assignees_add
                        if (issue.id, aid) not in existing_pairs
                    ]
                    if to_create:
                        IssueAssignee.objects.bulk_create(to_create, batch_size=100, ignore_conflicts=True)
                remove_set = set(assignees_remove or [])
                add_list = assignees_add or []
                for issue in issues:
                    cur = [a for a in old_assignees_by_issue.get(issue.id, []) if a not in remove_set]
                    for a in add_list:
                        if a not in cur:
                            cur.append(a)
                    new_assignees_by_issue[issue.id] = cur

            # Labels
            new_labels_by_issue: dict[uuid.UUID, list[str]] = {}
            if labels_replace is not None:
                target_set = set(labels_replace)
                IssueLabel.objects.filter(issue_id__in=matched_ids).exclude(label_id__in=target_set).delete()
                existing_pairs = {
                    (iid, str(lid))
                    for iid, lid in IssueLabel.objects.filter(
                        issue_id__in=matched_ids, label_id__in=target_set, deleted_at__isnull=True
                    ).values_list("issue_id", "label_id")
                }
                to_create = [
                    IssueLabel(
                        label_id=lid,
                        issue_id=issue.id,
                        project_id=project_id,
                        workspace_id=project.workspace_id,
                        created_by_id=issue.created_by_id or request.user.id,
                        updated_by_id=request.user.id,
                    )
                    for issue in issues
                    for lid in labels_replace
                    if (issue.id, lid) not in existing_pairs
                ]
                if to_create:
                    IssueLabel.objects.bulk_create(to_create, batch_size=100, ignore_conflicts=True)
                for issue in issues:
                    new_labels_by_issue[issue.id] = list(labels_replace)
            elif labels_add is not None or labels_remove is not None:
                if labels_remove:
                    IssueLabel.objects.filter(issue_id__in=matched_ids, label_id__in=labels_remove).delete()
                if labels_add:
                    existing_pairs = {
                        (iid, str(lid))
                        for iid, lid in IssueLabel.objects.filter(
                            issue_id__in=matched_ids, label_id__in=labels_add, deleted_at__isnull=True
                        ).values_list("issue_id", "label_id")
                    }
                    to_create = [
                        IssueLabel(
                            label_id=lid,
                            issue_id=issue.id,
                            project_id=project_id,
                            workspace_id=project.workspace_id,
                            created_by_id=issue.created_by_id or request.user.id,
                            updated_by_id=request.user.id,
                        )
                        for issue in issues
                        for lid in labels_add
                        if (issue.id, lid) not in existing_pairs
                    ]
                    if to_create:
                        IssueLabel.objects.bulk_create(to_create, batch_size=100, ignore_conflicts=True)
                remove_set = set(labels_remove or [])
                add_list = labels_add or []
                for issue in issues:
                    cur = [
                        label_id
                        for label_id in old_labels_by_issue.get(issue.id, [])
                        if label_id not in remove_set
                    ]
                    for label_id in add_list:
                        if label_id not in cur:
                            cur.append(label_id)
                    new_labels_by_issue[issue.id] = cur

            # Workspace Tags
            if tags_replace is not None:
                target_set = set(tags_replace)
                IssueTag.objects.filter(issue_id__in=matched_ids).exclude(tag_id__in=target_set).delete()
                existing_pairs = {
                    (iid, str(tid))
                    for iid, tid in IssueTag.objects.filter(
                        issue_id__in=matched_ids, tag_id__in=target_set, deleted_at__isnull=True
                    ).values_list("issue_id", "tag_id")
                }
                to_create = [
                    IssueTag(
                        tag_id=tid,
                        issue_id=issue.id,
                        project_id=project_id,
                        workspace_id=project.workspace_id,
                        created_by_id=request.user.id,
                        updated_by_id=request.user.id,
                    )
                    for issue in issues
                    for tid in tags_replace
                    if (issue.id, tid) not in existing_pairs
                ]
                if to_create:
                    IssueTag.objects.bulk_create(to_create, batch_size=100, ignore_conflicts=True)
            elif tags_add is not None or tags_remove is not None:
                if tags_remove:
                    IssueTag.objects.filter(issue_id__in=matched_ids, tag_id__in=tags_remove).delete()
                if tags_add:
                    existing_pairs = {
                        (iid, str(tid))
                        for iid, tid in IssueTag.objects.filter(
                            issue_id__in=matched_ids, tag_id__in=tags_add, deleted_at__isnull=True
                        ).values_list("issue_id", "tag_id")
                    }
                    to_create = [
                        IssueTag(
                            tag_id=tid,
                            issue_id=issue.id,
                            project_id=project_id,
                            workspace_id=project.workspace_id,
                            created_by_id=request.user.id,
                            updated_by_id=request.user.id,
                        )
                        for issue in issues
                        for tid in tags_add
                        if (issue.id, tid) not in existing_pairs
                    ]
                    if to_create:
                        IssueTag.objects.bulk_create(to_create, batch_size=100, ignore_conflicts=True)

            # Modules
            affected_module_ids = []
            if modules_remove:
                existing_mod_links = list(
                    ModuleIssue.objects.filter(
                        issue_id__in=matched_ids, module_id__in=modules_remove, deleted_at__isnull=True
                    ).select_related("module")
                )
                for link in existing_mod_links:
                    removed_module_names[str(link.module_id)] = link.module.name if link.module else ""
                    module_removes_done.append((str(link.issue_id), str(link.module_id)))
                if existing_mod_links:
                    ModuleIssue.objects.filter(id__in=[link.id for link in existing_mod_links]).delete()
                affected_module_ids.extend(modules_remove)

            if modules_add:
                existing_pairs = {
                    (iid, str(mid))
                    for iid, mid in ModuleIssue.objects.filter(
                        issue_id__in=matched_ids, module_id__in=modules_add, deleted_at__isnull=True
                    ).values_list("issue_id", "module_id")
                }
                to_create = []
                for issue in issues:
                    for mid in modules_add:
                        if (issue.id, mid) not in existing_pairs:
                            to_create.append(
                                ModuleIssue(
                                    module_id=mid,
                                    issue_id=issue.id,
                                    project_id=project_id,
                                    workspace_id=project.workspace_id,
                                    created_by_id=request.user.id,
                                    updated_by_id=request.user.id,
                                )
                            )
                            module_adds_created.append((str(issue.id), mid))
                if to_create:
                    ModuleIssue.objects.bulk_create(to_create, batch_size=100, ignore_conflicts=True)
                affected_module_ids.extend(modules_add)

            if affected_module_ids:
                check_linked_module_time_budgets(list(dict.fromkeys(affected_module_ids)))

            # Cycle
            if has_cycle_update:
                if target_cycle_id is None:
                    existing_cycle_rows = list(
                        CycleIssue.objects.filter(issue_id__in=matched_ids, deleted_at__isnull=True).select_related(
                            "cycle"
                        )
                    )
                    by_cycle: dict[str, tuple[str, list[str]]] = {}
                    for row in existing_cycle_rows:
                        cid = str(row.cycle_id)
                        cname = row.cycle.name if row.cycle else ""
                        by_cycle.setdefault(cid, (cname, []))[1].append(str(row.issue_id))
                    cycle_deleted_entries = [(cid, cname, iids) for cid, (cname, iids) in by_cycle.items()]
                    if existing_cycle_rows:
                        CycleIssue.objects.filter(id__in=[row.id for row in existing_cycle_rows]).delete()
                else:
                    existing_cycle_rows = list(
                        CycleIssue.objects.filter(issue_id__in=matched_ids, deleted_at__isnull=True)
                    )
                    existing_by_issue = {row.issue_id: row for row in existing_cycle_rows}
                    rows_to_move = []
                    new_rows = []
                    for issue in issues:
                        row = existing_by_issue.get(issue.id)
                        if row is None:
                            new_rows.append(
                                CycleIssue(
                                    project_id=project_id,
                                    workspace_id=project.workspace_id,
                                    cycle_id=target_cycle_id,
                                    issue_id=issue.id,
                                )
                            )
                        elif str(row.cycle_id) != target_cycle_id:
                            cycle_updated_activity.append(
                                {
                                    "old_cycle_id": str(row.cycle_id),
                                    "new_cycle_id": target_cycle_id,
                                    "issue_id": str(issue.id),
                                }
                            )
                            row.cycle_id = target_cycle_id
                            rows_to_move.append(row)
                    if new_rows:
                        cycle_created_records = CycleIssue.objects.bulk_create(
                            new_rows, ignore_conflicts=True, batch_size=100
                        )
                    if rows_to_move:
                        CycleIssue.objects.bulk_update(rows_to_move, ["cycle_id"], batch_size=100)

            actor_id_str = str(request.user.id)
            project_id_str = str(project_id)
            origin_url = base_host(request=request, is_app=True)
            has_issue_field_changes = bool(
                target_state is not None
                or "priority" in updates
                or has_parent_update
                or has_start_date
                or has_target_date
                or has_deadline_at
                or assignees_replace is not None
                or assignees_add is not None
                or assignees_remove is not None
                or labels_replace is not None
                or labels_add is not None
                or labels_remove is not None
            )

            def _dispatch_activities():
                if has_issue_field_changes:
                    for issue in issues:
                        req_payload: dict[str, object] = {}
                        if target_state is not None:
                            req_payload["state"] = str(target_state.id)
                        if "priority" in updates:
                            req_payload["priority"] = updates["priority"]
                        if has_parent_update:
                            req_payload["parent"] = target_parent_id
                        if issue.id in per_issue_dates:
                            dp = per_issue_dates[issue.id]
                            if "start_date" in dp:
                                req_payload["start_date"] = str(dp["start_date"]) if dp["start_date"] else None
                            if "target_date" in dp:
                                req_payload["target_date"] = str(dp["target_date"]) if dp["target_date"] else None
                            if "deadline_at" in dp:
                                req_payload["deadline_at"] = (
                                    dp["deadline_at"].isoformat() if dp["deadline_at"] else None
                                )
                        if issue.id in new_assignees_by_issue:
                            req_payload["assignees"] = new_assignees_by_issue[issue.id]
                        if issue.id in new_labels_by_issue:
                            req_payload["labels"] = new_labels_by_issue[issue.id]
                        issue_activity.delay(
                            type="issue.activity.updated",
                            requested_data=json.dumps(req_payload, cls=DjangoJSONEncoder),
                            actor_id=actor_id_str,
                            issue_id=str(issue.id),
                            project_id=project_id_str,
                            current_instance=json.dumps(snapshots[issue.id], cls=DjangoJSONEncoder),
                            epoch=epoch,
                            origin=origin_url,
                        )
                for iid_str, mid_str in module_adds_created:
                    issue_activity.delay(
                        type="module.activity.created",
                        requested_data=json.dumps({"module_id": mid_str}),
                        actor_id=actor_id_str,
                        issue_id=iid_str,
                        project_id=project_id_str,
                        current_instance=None,
                        epoch=epoch,
                        origin=origin_url,
                    )
                for iid_str, mid_str in module_removes_done:
                    issue_activity.delay(
                        type="module.activity.deleted",
                        requested_data=json.dumps({"module_id": mid_str}),
                        actor_id=actor_id_str,
                        issue_id=iid_str,
                        project_id=project_id_str,
                        current_instance=json.dumps({"module_name": removed_module_names.get(mid_str, "")}),
                        epoch=epoch,
                        origin=origin_url,
                    )
                if cycle_created_records or cycle_updated_activity:
                    from django.core import serializers as django_serializers

                    issue_activity.delay(
                        type="cycle.activity.created",
                        requested_data=json.dumps({"cycles_list": [str(i.id) for i in issues]}),
                        actor_id=actor_id_str,
                        issue_id=None,
                        project_id=project_id_str,
                        current_instance=json.dumps(
                            {
                                "updated_cycle_issues": cycle_updated_activity,
                                "created_cycle_issues": django_serializers.serialize("json", cycle_created_records),
                            }
                        ),
                        epoch=epoch,
                        origin=origin_url,
                    )
                for cid, cname, iids in cycle_deleted_entries:
                    issue_activity.delay(
                        type="cycle.activity.deleted",
                        requested_data=json.dumps({"cycle_id": cid, "cycle_name": cname, "issues": iids}),
                        actor_id=actor_id_str,
                        issue_id=None,
                        project_id=project_id_str,
                        current_instance=None,
                        epoch=epoch,
                        origin=origin_url,
                    )

            transaction.on_commit(_dispatch_activities)

        return Response(
            {
                "dry_run": False,
                "matched_count": len(issues),
                "updated_count": len(issues),
                "not_found_ids": not_found_ids,
                "updated_ids": [str(issue.id) for issue in issues],
                "updated_keys": [f"{project.identifier}-{issue.sequence_id}" for issue in issues],
            },
            status=status.HTTP_200_OK,
        )


class LabelListCreateAPIEndpoint(BaseAPIView):
    """Label List and Create Endpoint"""

    serializer_class = LabelSerializer
    model = Label
    permission_classes = [ProjectMemberPermission]
    use_read_replica = True

    def get_queryset(self):
        return (
            Label.objects.filter(workspace__slug=self.kwargs.get("slug"))
            .filter(project_id=self.kwargs.get("project_id"))
            .filter(
                project_id__in=projects_for_user(self.request.user, self.kwargs.get("slug")).values("pk"),
            )
            .filter(project__archived_at__isnull=True)
            .select_related("project")
            .select_related("workspace")
            .select_related("parent")
            .distinct()
            .order_by(self.kwargs.get("order_by", "-created_at"))
        )

    @label_docs(
        operation_id="create_label",
        description="Create a new label in the specified project with name, color, and description.",
        request=OpenApiRequest(
            request=LabelCreateUpdateSerializer,
            examples=[LABEL_CREATE_EXAMPLE],
        ),
        responses={
            201: OpenApiResponse(
                description="Label created successfully",
                response=LabelSerializer,
                examples=[LABEL_EXAMPLE],
            ),
            400: INVALID_REQUEST_RESPONSE,
            409: LABEL_NAME_EXISTS_RESPONSE,
        },
    )
    def post(self, request, slug, project_id):
        """Create label

        Create a new label in the specified project with name, color, and description.
        Supports external ID tracking for integration purposes.
        """
        try:
            serializer = LabelCreateUpdateSerializer(data=request.data)
            if serializer.is_valid():
                if (
                    request.data.get("external_id")
                    and request.data.get("external_source")
                    and Label.objects.filter(
                        project_id=project_id,
                        workspace__slug=slug,
                        external_source=request.data.get("external_source"),
                        external_id=request.data.get("external_id"),
                    ).exists()
                ):
                    label = Label.objects.filter(
                        workspace__slug=slug,
                        project_id=project_id,
                        external_id=request.data.get("external_id"),
                        external_source=request.data.get("external_source"),
                    ).first()
                    return Response(
                        {
                            "error": "Label with the same external id and external source already exists",
                            "id": str(label.id),
                        },
                        status=status.HTTP_409_CONFLICT,
                    )

                serializer.save(project_id=project_id)
                label = Label.objects.get(pk=serializer.instance.id)
                serializer = LabelSerializer(label)
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except IntegrityError:
            label = Label.objects.filter(
                workspace__slug=slug,
                project_id=project_id,
                name=request.data.get("name"),
            ).first()
            return Response(
                {
                    "error": "Label with the same name already exists in the project",
                    "id": str(label.id),
                },
                status=status.HTTP_409_CONFLICT,
            )

    @label_docs(
        operation_id="list_labels",
        description="Retrieve all labels in a project. Supports filtering by name and color.",
        parameters=[
            CURSOR_PARAMETER,
            PER_PAGE_PARAMETER,
            ORDER_BY_PARAMETER,
            FIELDS_PARAMETER,
            EXPAND_PARAMETER,
        ],
        responses={
            200: create_paginated_response(
                LabelSerializer,
                "PaginatedLabelResponse",
                "Paginated list of labels",
                "Paginated Labels",
            ),
            400: INVALID_REQUEST_RESPONSE,
            404: PROJECT_NOT_FOUND_RESPONSE,
        },
    )
    def get(self, request, slug, project_id):
        """List labels

        Retrieve all labels in the project.
        """
        return self.paginate(
            request=request,
            queryset=(self.get_queryset()),
            on_results=lambda labels: LabelSerializer(labels, many=True, fields=self.fields, expand=self.expand).data,
        )


class LabelDetailAPIEndpoint(LabelListCreateAPIEndpoint):
    """Label Detail Endpoint"""

    serializer_class = LabelSerializer
    model = Label
    permission_classes = [ProjectMemberPermission]
    use_read_replica = True

    @label_docs(
        operation_id="get_labels",
        description="Retrieve details of a specific label.",
        parameters=[
            LABEL_ID_PARAMETER,
        ],
        responses={
            200: OpenApiResponse(
                description="Labels",
                response=LabelSerializer,
                examples=[LABEL_EXAMPLE],
            ),
            404: LABEL_NOT_FOUND_RESPONSE,
        },
    )
    def get(self, request, slug, project_id, pk):
        """Retrieve label

        Retrieve details of a specific label.
        """
        label = self.get_queryset().get(pk=pk)
        serializer = LabelSerializer(label)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @label_docs(
        operation_id="update_label",
        description="Partially update an existing label's properties like name, color, or description.",
        parameters=[
            LABEL_ID_PARAMETER,
        ],
        request=OpenApiRequest(
            request=LabelCreateUpdateSerializer,
            examples=[LABEL_UPDATE_EXAMPLE],
        ),
        responses={
            200: OpenApiResponse(
                description="Label updated successfully",
                response=LabelSerializer,
                examples=[LABEL_EXAMPLE],
            ),
            400: INVALID_REQUEST_RESPONSE,
            404: LABEL_NOT_FOUND_RESPONSE,
            409: EXTERNAL_ID_EXISTS_RESPONSE,
        },
    )
    def patch(self, request, slug, project_id, pk):
        """Update label

        Partially update an existing label's properties like name, color, or description.
        Validates external ID uniqueness if provided.
        """
        label = self.get_queryset().get(pk=pk)
        serializer = LabelCreateUpdateSerializer(label, data=request.data, partial=True)
        if serializer.is_valid():
            if (
                request.data.get("external_id")
                and request.data.get("external_source")
                and Label.objects.filter(
                    project_id=project_id,
                    workspace__slug=slug,
                    external_source=request.data.get("external_source"),
                    external_id=request.data.get("external_id"),
                )
                .exclude(id=pk)
                .exists()
            ):
                return Response(
                    {
                        "error": "Label with the same external id and external source already exists",
                        "id": str(label.id),
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            serializer.save()
            label = Label.objects.get(pk=serializer.instance.id)
            serializer = LabelSerializer(label)
            return Response(serializer.data, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @label_docs(
        operation_id="delete_label",
        description="Permanently remove a label from the project. This action cannot be undone.",
        parameters=[
            LABEL_ID_PARAMETER,
        ],
        responses={
            204: DELETED_RESPONSE,
            404: LABEL_NOT_FOUND_RESPONSE,
        },
    )
    def delete(self, request, slug, project_id, pk):
        """Delete label

        Permanently remove a label from the project.
        This action cannot be undone.
        """
        label = self.get_queryset().get(pk=pk)
        label.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class IssueLinkListCreateAPIEndpoint(BaseAPIView):
    """Work Item Link List and Create Endpoint"""

    serializer_class = IssueLinkSerializer
    model = IssueLink
    permission_classes = [ProjectEntityPermission]
    use_read_replica = True

    def get_queryset(self):
        return (
            IssueLink.objects.filter(workspace__slug=self.kwargs.get("slug"))
            .filter(project_id=self.kwargs.get("project_id"))
            .filter(issue_id=self.kwargs.get("issue_id"))
            .filter(
                project_id__in=projects_for_user(self.request.user, self.kwargs.get("slug")).values("pk"),
            )
            .filter(project__archived_at__isnull=True)
            .order_by(self.kwargs.get("order_by", "-created_at"))
            .distinct()
        )

    @issue_link_docs(
        operation_id="list_work_item_links",
        description="Retrieve all links associated with a work item. Supports filtering by URL, title, and metadata.",
        parameters=[
            ISSUE_ID_PARAMETER,
            CURSOR_PARAMETER,
            PER_PAGE_PARAMETER,
            ORDER_BY_PARAMETER,
            FIELDS_PARAMETER,
            EXPAND_PARAMETER,
        ],
        responses={
            200: create_paginated_response(
                IssueLinkSerializer,
                "PaginatedIssueLinkResponse",
                "Paginated list of work item links",
                "Paginated Work Item Links",
            ),
            400: INVALID_REQUEST_RESPONSE,
            404: ISSUE_NOT_FOUND_RESPONSE,
        },
    )
    def get(self, request, slug, project_id, issue_id):
        """List work item links

        Retrieve all links associated with a work item.
        """
        return self.paginate(
            request=request,
            queryset=(self.get_queryset()),
            on_results=lambda issue_links: (
                IssueLinkSerializer(issue_links, many=True, fields=self.fields, expand=self.expand).data
            ),
        )

    @issue_link_docs(
        operation_id="create_work_item_link",
        description="Add a new external link to a work item with URL, title, and metadata.",
        parameters=[
            ISSUE_ID_PARAMETER,
        ],
        request=OpenApiRequest(
            request=IssueLinkCreateSerializer,
            examples=[ISSUE_LINK_CREATE_EXAMPLE],
        ),
        responses={
            201: OpenApiResponse(
                description="Work item link created successfully",
                response=IssueLinkSerializer,
                examples=[ISSUE_LINK_EXAMPLE],
            ),
            400: INVALID_REQUEST_RESPONSE,
            404: ISSUE_NOT_FOUND_RESPONSE,
        },
    )
    def post(self, request, slug, project_id, issue_id):
        """Create issue link

        Add a new external link to a work item with URL, title, and metadata.
        Automatically tracks link creation activity.
        """
        serializer = IssueLinkCreateSerializer(data=request.data)
        if serializer.is_valid():
            serializer.save(project_id=project_id, issue_id=issue_id)
            crawl_work_item_link_title.delay(serializer.instance.id, serializer.instance.url)
            link = IssueLink.objects.get(pk=serializer.instance.id)
            link.created_by_id = request.data.get("created_by", request.user.id)
            link.save(update_fields=["created_by"])
            issue_activity.delay(
                type="link.activity.created",
                requested_data=json.dumps(serializer.data, cls=DjangoJSONEncoder),
                issue_id=str(self.kwargs.get("issue_id")),
                project_id=str(self.kwargs.get("project_id")),
                actor_id=str(link.created_by_id),
                current_instance=None,
                epoch=int(timezone.now().timestamp()),
            )
            serializer = IssueLinkSerializer(link)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class IssueLinkDetailAPIEndpoint(BaseAPIView):
    """Issue Link Detail Endpoint"""

    permission_classes = [ProjectEntityPermission]

    model = IssueLink
    serializer_class = IssueLinkSerializer
    use_read_replica = True

    def get_queryset(self):
        return (
            IssueLink.objects.filter(workspace__slug=self.kwargs.get("slug"))
            .filter(project_id=self.kwargs.get("project_id"))
            .filter(issue_id=self.kwargs.get("issue_id"))
            .filter(
                project_id__in=projects_for_user(self.request.user, self.kwargs.get("slug")).values("pk"),
            )
            .filter(project__archived_at__isnull=True)
            .order_by(self.kwargs.get("order_by", "-created_at"))
            .distinct()
        )

    @issue_link_docs(
        operation_id="retrieve_work_item_link",
        description="Retrieve details of a specific work item link.",
        parameters=[
            ISSUE_ID_PARAMETER,
            LINK_ID_PARAMETER,
            CURSOR_PARAMETER,
            PER_PAGE_PARAMETER,
            FIELDS_PARAMETER,
            EXPAND_PARAMETER,
        ],
        responses={
            200: create_paginated_response(
                IssueLinkSerializer,
                "PaginatedIssueLinkDetailResponse",
                "Work item link details or paginated list",
                "Work Item Link Details",
            ),
            404: OpenApiResponse(description="Issue not found"),
        },
    )
    def get(self, request, slug, project_id, issue_id, pk):
        """Retrieve work item link

        Retrieve details of a specific work item link.
        """
        if pk is None:
            issue_links = self.get_queryset()
            serializer = IssueLinkSerializer(issue_links, fields=self.fields, expand=self.expand)
            return self.paginate(
                request=request,
                queryset=(self.get_queryset()),
                on_results=lambda issue_links: (
                    IssueLinkSerializer(issue_links, many=True, fields=self.fields, expand=self.expand).data
                ),
            )
        issue_link = self.get_queryset().get(pk=pk)
        serializer = IssueLinkSerializer(issue_link, fields=self.fields, expand=self.expand)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @issue_link_docs(
        operation_id="update_issue_link",
        description="Modify the URL, title, or metadata of an existing issue link.",
        parameters=[
            ISSUE_ID_PARAMETER,
            LINK_ID_PARAMETER,
        ],
        request=OpenApiRequest(
            request=IssueLinkUpdateSerializer,
            examples=[ISSUE_LINK_UPDATE_EXAMPLE],
        ),
        responses={
            200: OpenApiResponse(
                description="Issue link updated successfully",
                response=IssueLinkSerializer,
                examples=[ISSUE_LINK_EXAMPLE],
            ),
            400: INVALID_REQUEST_RESPONSE,
            404: LINK_NOT_FOUND_RESPONSE,
        },
    )
    def patch(self, request, slug, project_id, issue_id, pk):
        """Update issue link

        Modify the URL, title, or metadata of an existing issue link.
        Tracks all changes in issue activity logs.
        """
        issue_link = IssueLink.objects.get(workspace__slug=slug, project_id=project_id, issue_id=issue_id, pk=pk)
        requested_data = json.dumps(request.data, cls=DjangoJSONEncoder)
        current_instance = json.dumps(IssueLinkSerializer(issue_link).data, cls=DjangoJSONEncoder)
        serializer = IssueLinkSerializer(issue_link, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            crawl_work_item_link_title.delay(serializer.data.get("id"), serializer.data.get("url"))
            issue_activity.delay(
                type="link.activity.updated",
                requested_data=requested_data,
                actor_id=str(request.user.id),
                issue_id=str(issue_id),
                project_id=str(project_id),
                current_instance=current_instance,
                epoch=int(timezone.now().timestamp()),
            )
            serializer = IssueLinkSerializer(issue_link)
            return Response(serializer.data, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @issue_link_docs(
        operation_id="delete_work_item_link",
        description="Permanently remove an external link from a work item.",
        parameters=[
            ISSUE_ID_PARAMETER,
            LINK_ID_PARAMETER,
        ],
        responses={
            204: OpenApiResponse(description="Work item link deleted successfully"),
            404: OpenApiResponse(description="Work item link not found"),
        },
    )
    def delete(self, request, slug, project_id, issue_id, pk):
        """Delete work item link

        Permanently remove an external link from a work item.
        Records deletion activity for audit purposes.
        """
        issue_link = IssueLink.objects.get(workspace__slug=slug, project_id=project_id, issue_id=issue_id, pk=pk)
        current_instance = json.dumps(IssueLinkSerializer(issue_link).data, cls=DjangoJSONEncoder)
        issue_activity.delay(
            type="link.activity.deleted",
            requested_data=json.dumps({"link_id": str(pk)}),
            actor_id=str(request.user.id),
            issue_id=str(issue_id),
            project_id=str(project_id),
            current_instance=current_instance,
            epoch=int(timezone.now().timestamp()),
        )
        issue_link.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class IssueCommentListCreateAPIEndpoint(BaseAPIView):
    """Issue Comment List and Create Endpoint"""

    serializer_class = IssueCommentSerializer
    model = IssueComment
    webhook_event = "issue_comment"
    permission_classes = [ProjectLitePermission]
    use_read_replica = True

    def get_queryset(self):
        order_by = self.request.query_params.get("order_by", "-created_at")
        if order_by not in ("created_at", "-created_at", "updated_at", "-updated_at"):
            order_by = "-created_at"
        queryset = (
            IssueComment.objects.filter(workspace__slug=self.kwargs.get("slug"))
            .filter(project_id=self.kwargs.get("project_id"))
            .filter(issue_id=self.kwargs.get("issue_id"))
            .filter(
                project_id__in=projects_for_user(self.request.user, self.kwargs.get("slug")).values("pk"),
            )
            .filter(project__archived_at__isnull=True)
            .select_related("workspace", "project", "issue", "actor")
            .annotate(
                is_member=Exists(
                    ProjectMember.objects.filter(
                        workspace__slug=self.kwargs.get("slug"),
                        project_id=self.kwargs.get("project_id"),
                        member_id=self.request.user.id,
                        is_active=True,
                    )
                )
            )
        )
        if "attachments" in (self.expand or []):
            queryset = queryset.prefetch_related(
                Prefetch(
                    "assets",
                    queryset=FileAsset.objects.filter(
                        entity_type=FileAsset.EntityTypeContext.COMMENT_ATTACHMENT,
                        is_uploaded=True,
                    ),
                )
            )
        queryset = _apply_comment_filters(queryset, self.request)
        return queryset.order_by(order_by, "id").distinct()

    @issue_comment_docs(
        operation_id="list_work_item_comments",
        description="Retrieve all comments for a work item.",
        parameters=[
            ISSUE_ID_PARAMETER,
            CURSOR_PARAMETER,
            PER_PAGE_PARAMETER,
            ORDER_BY_PARAMETER,
            FIELDS_PARAMETER,
            EXPAND_PARAMETER,
        ],
        responses={
            200: create_paginated_response(
                IssueCommentSerializer,
                "PaginatedIssueCommentResponse",
                "Paginated list of work item comments",
                "Paginated Work Item Comments",
            ),
            404: OpenApiResponse(description="Issue not found"),
        },
    )
    def get(self, request, slug, project_id, issue_id):
        """List work item comments

        Retrieve all comments for a work item.
        """
        expand = self.expand or []

        def serialize(issue_comments):
            comments = list(issue_comments)
            context = {}
            if "mentions" in expand:
                context["mentions_map"] = load_comment_mentions_map(comments)
            return IssueCommentSerializer(
                comments, many=True, fields=self.fields, expand=self.expand, context=context
            ).data

        return self.paginate(
            request=request,
            queryset=(self.get_queryset()),
            on_results=serialize,
        )

    @issue_comment_docs(
        operation_id="create_work_item_comment",
        description="Add a new comment to a work item with HTML content.",
        parameters=[
            ISSUE_ID_PARAMETER,
        ],
        request=OpenApiRequest(
            request=IssueCommentCreateSerializer,
            examples=[ISSUE_COMMENT_CREATE_EXAMPLE],
        ),
        responses={
            201: OpenApiResponse(
                description="Work item comment created successfully",
                response=IssueCommentSerializer,
                examples=[ISSUE_COMMENT_EXAMPLE],
            ),
            400: INVALID_REQUEST_RESPONSE,
            404: ISSUE_NOT_FOUND_RESPONSE,
            409: EXTERNAL_ID_EXISTS_RESPONSE,
        },
    )
    def post(self, request, slug, project_id, issue_id):
        """Create work item comment

        Add a new comment to a work item with HTML content.
        Supports external ID tracking for integration purposes.
        """
        # Validation check if the issue already exists
        if (
            request.data.get("external_id")
            and request.data.get("external_source")
            and IssueComment.objects.filter(
                project_id=project_id,
                workspace__slug=slug,
                external_source=request.data.get("external_source"),
                external_id=request.data.get("external_id"),
            ).exists()
        ):
            issue_comment = IssueComment.objects.filter(
                workspace__slug=slug,
                project_id=project_id,
                external_id=request.data.get("external_id"),
                external_source=request.data.get("external_source"),
            ).first()
            return Response(
                {
                    "error": "Work item comment with the same external id and external source already exists",
                    "id": str(issue_comment.id),
                },
                status=status.HTTP_409_CONFLICT,
            )

        serializer = IssueCommentCreateSerializer(data=request.data, context={"issue_id": issue_id})
        if serializer.is_valid():
            serializer.save(project_id=project_id, issue_id=issue_id, actor=request.user)
            issue_comment = IssueComment.objects.get(pk=serializer.instance.id)
            # Only service tokens may attribute comments to a custom created_by user (prevents actor spoofing)
            api_token = getattr(request, "api_token", None)
            actor_override = (
                request.data.get("created_by")
                if (
                    api_token is not None
                    and getattr(api_token, "is_service", False)
                    and request.data.get("created_by")
                )
                else request.user.id
            )
            issue_comment.created_at = request.data.get("created_at", timezone.now())
            issue_comment.created_by_id = actor_override
            issue_comment.actor_id = actor_override
            issue_comment.save(update_fields=["created_at", "created_by", "actor"])

            issue_activity.delay(
                type="comment.activity.created",
                requested_data=json.dumps(serializer.data, cls=DjangoJSONEncoder),
                actor_id=str(issue_comment.created_by_id),
                issue_id=str(self.kwargs.get("issue_id")),
                project_id=str(self.kwargs.get("project_id")),
                current_instance=None,
                epoch=int(timezone.now().timestamp()),
                notification=True,
                origin=base_host(request=request, is_app=True),
            )

            # Send the model activity
            model_activity.delay(
                model_name="issue_comment",
                model_id=str(serializer.instance.id),
                requested_data=request.data,
                current_instance=None,
                actor_id=request.user.id,
                slug=slug,
                origin=base_host(request=request, is_app=True),
            )

            serializer = IssueCommentSerializer(issue_comment)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class IssueCommentDetailAPIEndpoint(BaseAPIView):
    """Work Item Comment Detail Endpoint"""

    serializer_class = IssueCommentSerializer
    model = IssueComment
    webhook_event = "issue_comment"
    permission_classes = [ProjectLitePermission]
    use_read_replica = True

    def can_manage_comment(self, request, slug, project_id, comment):
        return comment.actor_id == request.user.id or has_project_role(
            request.user, slug, project_id, [ROLE.ADMIN.value]
        )

    def get_queryset(self):
        return (
            IssueComment.objects.filter(workspace__slug=self.kwargs.get("slug"))
            .filter(project_id=self.kwargs.get("project_id"))
            .filter(issue_id=self.kwargs.get("issue_id"))
            .filter(
                project_id__in=projects_for_user(self.request.user, self.kwargs.get("slug")).values("pk"),
            )
            .filter(project__archived_at__isnull=True)
            .select_related("workspace", "project", "issue", "actor")
            .annotate(
                is_member=Exists(
                    ProjectMember.objects.filter(
                        workspace__slug=self.kwargs.get("slug"),
                        project_id=self.kwargs.get("project_id"),
                        member_id=self.request.user.id,
                        is_active=True,
                    )
                )
            )
            .order_by(self.kwargs.get("order_by", "-created_at"))
            .distinct()
        )

    @issue_comment_docs(
        operation_id="retrieve_work_item_comment",
        description="Retrieve details of a specific comment.",
        parameters=[
            ISSUE_ID_PARAMETER,
            COMMENT_ID_PARAMETER,
        ],
        responses={
            200: OpenApiResponse(
                description="Work item comments",
                response=IssueCommentSerializer,
                examples=[ISSUE_COMMENT_EXAMPLE],
            ),
            400: INVALID_REQUEST_RESPONSE,
            404: ISSUE_NOT_FOUND_RESPONSE,
        },
    )
    def get(self, request, slug, project_id, issue_id, pk):
        """Retrieve issue comment

        Retrieve details of a specific comment.
        """
        issue_comment = self.get_queryset().get(pk=pk)
        serializer = IssueCommentSerializer(issue_comment, fields=self.fields, expand=self.expand)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @issue_comment_docs(
        operation_id="update_work_item_comment",
        description="Modify the content of an existing comment on a work item.",
        parameters=[
            ISSUE_ID_PARAMETER,
            COMMENT_ID_PARAMETER,
        ],
        request=OpenApiRequest(
            request=IssueCommentCreateSerializer,
            examples=[ISSUE_COMMENT_UPDATE_EXAMPLE],
        ),
        responses={
            200: OpenApiResponse(
                description="Work item comment updated successfully",
                response=IssueCommentSerializer,
                examples=[ISSUE_COMMENT_EXAMPLE],
            ),
            400: INVALID_REQUEST_RESPONSE,
            404: COMMENT_NOT_FOUND_RESPONSE,
            409: EXTERNAL_ID_EXISTS_RESPONSE,
        },
    )
    def patch(self, request, slug, project_id, issue_id, pk):
        """Update work item comment

        Modify the content of an existing comment on a work item.
        Validates external ID uniqueness if provided.
        """
        issue_comment = IssueComment.objects.get(workspace__slug=slug, project_id=project_id, issue_id=issue_id, pk=pk)
        if not self.can_manage_comment(request, slug, project_id, issue_comment):
            return Response({"error": "You can only change your own comments."}, status=status.HTTP_403_FORBIDDEN)
        requested_data = json.dumps(self.request.data, cls=DjangoJSONEncoder)
        current_instance = json.dumps(IssueCommentSerializer(issue_comment).data, cls=DjangoJSONEncoder)

        # Validation check if the issue already exists
        if (
            request.data.get("external_id")
            and (issue_comment.external_id != str(request.data.get("external_id")))
            and IssueComment.objects.filter(
                project_id=project_id,
                workspace__slug=slug,
                external_source=request.data.get("external_source", issue_comment.external_source),
                external_id=request.data.get("external_id"),
            ).exists()
        ):
            return Response(
                {
                    "error": "Work item comment with the same external id and external source already exists",
                    "id": str(issue_comment.id),
                },
                status=status.HTTP_409_CONFLICT,
            )

        serializer = IssueCommentCreateSerializer(issue_comment, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            issue_activity.delay(
                type="comment.activity.updated",
                requested_data=requested_data,
                actor_id=str(request.user.id),
                issue_id=str(issue_id),
                project_id=str(project_id),
                current_instance=current_instance,
                epoch=int(timezone.now().timestamp()),
                notification=True,
                origin=base_host(request=request, is_app=True),
            )
            # Send the model activity
            model_activity.delay(
                model_name="issue_comment",
                model_id=str(pk),
                requested_data=request.data,
                current_instance=current_instance,
                actor_id=request.user.id,
                slug=slug,
                origin=base_host(request=request, is_app=True),
            )

            issue_comment = IssueComment.objects.get(pk=serializer.instance.id)
            serializer = IssueCommentSerializer(issue_comment)
            return Response(serializer.data, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @issue_comment_docs(
        operation_id="delete_work_item_comment",
        description="Permanently remove a comment from a work item. Records deletion activity for audit purposes.",
        parameters=[
            ISSUE_ID_PARAMETER,
            COMMENT_ID_PARAMETER,
        ],
        responses={
            204: OpenApiResponse(description="Work item comment deleted successfully"),
            404: COMMENT_NOT_FOUND_RESPONSE,
        },
    )
    def delete(self, request, slug, project_id, issue_id, pk):
        """Delete issue comment

        Permanently remove a comment from a work item.
        Records deletion activity for audit purposes.
        """
        issue_comment = IssueComment.objects.get(workspace__slug=slug, project_id=project_id, issue_id=issue_id, pk=pk)
        if not self.can_manage_comment(request, slug, project_id, issue_comment):
            return Response({"error": "You can only delete your own comments."}, status=status.HTTP_403_FORBIDDEN)
        current_instance = json.dumps(IssueCommentSerializer(issue_comment).data, cls=DjangoJSONEncoder)
        issue_comment.delete()
        issue_activity.delay(
            type="comment.activity.deleted",
            requested_data=json.dumps({"comment_id": str(pk)}),
            actor_id=str(request.user.id),
            issue_id=str(issue_id),
            project_id=str(project_id),
            current_instance=current_instance,
            epoch=int(timezone.now().timestamp()),
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class WorkspaceCommentListAPIEndpoint(BaseAPIView):
    """List and search comments across accessible projects, one project, or a batch of work items."""

    serializer_class = WorkspaceIssueCommentSerializer
    model = IssueComment
    use_read_replica = True

    def get_permissions(self):
        if "project_id" in self.kwargs:
            return [ProjectLitePermission()]
        return [IsAuthenticated()]

    def get(self, request, slug, project_id=None):
        if project_id is None:
            if not is_workspace_admin(request.user, slug) and not WorkspaceMember.objects.filter(
                workspace__slug=slug,
                member=request.user,
                is_active=True,
                is_instance_admin_access=False,
                role__gt=ROLE.CLIENT.value,
            ).exists():
                raise PermissionDenied("You do not have access to this workspace.")

        accessible_projects = projects_for_user(request.user, slug).values("pk")
        queryset = (
            IssueComment.objects.filter(
                workspace__slug=slug,
                project_id__in=accessible_projects,
                project__archived_at__isnull=True,
                issue__deleted_at__isnull=True,
                issue__archived_at__isnull=True,
                issue__is_draft=False,
            )
            .exclude(issue__state__group=StateGroup.TRIAGE.value)
            .select_related("workspace", "project", "issue", "actor")
            .prefetch_related(
                Prefetch(
                    "assets",
                    queryset=FileAsset.objects.filter(
                        entity_type=FileAsset.EntityTypeContext.COMMENT_ATTACHMENT,
                        is_uploaded=True,
                    ),
                )
            )
            .annotate(
                is_member=Exists(
                    ProjectMember.objects.filter(
                        workspace__slug=slug,
                        project_id=OuterRef("project_id"),
                        member_id=request.user.id,
                        is_active=True,
                    )
                )
            )
        )

        target_project_id = project_id or request.query_params.get("project_id")
        if target_project_id:
            queryset = queryset.filter(project_id=target_project_id)

        raw_issues = request.query_params.get("issue_ids") or request.query_params.get("issue_id")
        if raw_issues:
            issue_ids = _parse_uuid_list(raw_issues, "issue_id", max_items=100)
            if issue_ids:
                queryset = queryset.filter(issue_id__in=issue_ids)

        queryset = _apply_comment_filters(queryset, request)

        order_by = request.query_params.get("order_by", "-created_at")
        if order_by not in ("created_at", "-created_at", "updated_at", "-updated_at"):
            order_by = "-created_at"
        queryset = queryset.order_by(order_by, "id")

        def serialize(issue_comments):
            comments = list(issue_comments)
            mentions_map = load_comment_mentions_map(comments)
            return WorkspaceIssueCommentSerializer(
                comments,
                many=True,
                fields=self.fields,
                expand=self.expand,
                context={"mentions_map": mentions_map, "include_mentions": True, "include_attachments": True},
            ).data

        return self.paginate(request=request, queryset=queryset, on_results=serialize)


class IssueActivityListAPIEndpoint(BaseAPIView):
    permission_classes = [ProjectEntityPermission]
    use_read_replica = True

    @issue_activity_docs(
        operation_id="list_work_item_activities",
        description="Retrieve all activities for a work item. Supports filtering by activity type and date range.",
        parameters=[
            ISSUE_ID_PARAMETER,
            CURSOR_PARAMETER,
            PER_PAGE_PARAMETER,
            ORDER_BY_PARAMETER,
            FIELDS_PARAMETER,
            EXPAND_PARAMETER,
        ],
        responses={
            200: create_paginated_response(
                IssueActivitySerializer,
                "PaginatedIssueActivityResponse",
                "Paginated list of issue activities",
                "Paginated Issue Activities",
            ),
            400: INVALID_REQUEST_RESPONSE,
            404: ISSUE_NOT_FOUND_RESPONSE,
        },
    )
    def get(self, request, slug, project_id, issue_id):
        """List issue activities

        Retrieve chronological activity logs for an issue.
        Excludes comment, vote, reaction, and draft activities.
        """
        issue_activities = (
            IssueActivity.objects.filter(issue_id=issue_id, workspace__slug=slug, project_id=project_id)
            .filter(
                ~Q(field__in=["comment", "vote", "reaction", "draft"]),
                project_id__in=projects_for_user(self.request.user, self.kwargs.get("slug")).values("pk"),
            )
            .filter(project__archived_at__isnull=True)
            .select_related("actor", "workspace", "issue", "project")
        ).order_by(request.GET.get("order_by", "created_at"))

        return self.paginate(
            request=request,
            queryset=(issue_activities),
            on_results=lambda issue_activity: (
                IssueActivitySerializer(issue_activity, many=True, fields=self.fields, expand=self.expand).data
            ),
        )


class IssueActivityDetailAPIEndpoint(BaseAPIView):
    """Issue Activity Detail Endpoint"""

    permission_classes = [ProjectEntityPermission]
    use_read_replica = True

    @issue_activity_docs(
        operation_id="retrieve_work_item_activity",
        description="Retrieve details of a specific activity.",
        parameters=[
            ISSUE_ID_PARAMETER,
            ACTIVITY_ID_PARAMETER,
            CURSOR_PARAMETER,
            PER_PAGE_PARAMETER,
            ORDER_BY_PARAMETER,
            FIELDS_PARAMETER,
            EXPAND_PARAMETER,
        ],
        responses={
            200: create_paginated_response(
                IssueActivitySerializer,
                "PaginatedIssueActivityDetailResponse",
                "Paginated list of work item activities",
                "Work Item Activity Details",
            ),
            400: INVALID_REQUEST_RESPONSE,
            404: ISSUE_NOT_FOUND_RESPONSE,
        },
    )
    def get(self, request, slug, project_id, issue_id, pk):
        """Retrieve issue activity

        Retrieve details of a specific activity.
        Excludes comment, vote, reaction, and draft activities.
        """
        issue_activity = (
            (
                IssueActivity.objects.filter(issue_id=issue_id, workspace__slug=slug, project_id=project_id, id=pk)
                .filter(
                    ~Q(field__in=["comment", "vote", "reaction", "draft"]),
                    project_id__in=projects_for_user(self.request.user, self.kwargs.get("slug")).values("pk"),
                )
                .filter(project__archived_at__isnull=True)
                .select_related("actor", "workspace", "issue", "project")
            )
            .order_by(request.GET.get("order_by", "created_at"))
            .first()
        )

        if not issue_activity:
            return Response({"message": "Activity not found.", "code": "NOT_FOUND"}, status=status.HTTP_404_NOT_FOUND)

        return Response(
            IssueActivitySerializer(issue_activity, fields=self.fields, expand=self.expand).data,
            status=status.HTTP_200_OK,
        )


class IssueAttachmentListCreateAPIEndpoint(BaseAPIView):
    """Issue Attachment List and Create Endpoint"""

    serializer_class = IssueAttachmentSerializer
    model = FileAsset
    use_read_replica = True

    @issue_attachment_docs(
        operation_id="create_work_item_attachment",
        description="Generate presigned URL for uploading file attachments to a work item.",
        parameters=[
            ISSUE_ID_PARAMETER,
        ],
        request=OpenApiRequest(
            request=IssueAttachmentUploadSerializer,
            examples=[ISSUE_ATTACHMENT_UPLOAD_EXAMPLE],
        ),
        responses={
            200: OpenApiResponse(
                description="Presigned download URL generated successfully",
                examples=[
                    OpenApiExample(
                        name="Work Item Attachment Response",
                        value={
                            "upload_data": {
                                "url": "https://s3.amazonaws.com/bucket/file.pdf?signed-url",
                                "fields": {
                                    "key": "file.pdf",
                                    "AWSAccessKeyId": "AKIAIOSFODNN7EXAMPLE",
                                    "policy": "EXAMPLE",
                                    "signature": "EXAMPLE",
                                    "acl": "public-read",
                                    "Content-Type": "application/pdf",
                                },
                            },
                            "asset_id": "550e8400-e29b-41d4-a716-446655440000",
                            "asset_url": "https://s3.amazonaws.com/bucket/file.pdf?signed-url",
                            "attachment": {
                                "id": "550e8400-e29b-41d4-a716-446655440000",
                                "name": "file.pdf",
                                "type": "application/pdf",
                                "size": 1234567890,
                                "url": "https://s3.amazonaws.com/bucket/file.pdf?signed-url",
                            },
                        },
                    )
                ],
            ),
            400: OpenApiResponse(
                description="Validation error",
                examples=[
                    OpenApiExample(
                        name="Missing required fields",
                        value={
                            "error": "Name and size are required fields.",
                            "status": False,
                        },
                    ),
                    OpenApiExample(
                        name="Invalid file type",
                        value={"error": "Invalid file type.", "status": False},
                    ),
                ],
            ),
            404: OpenApiResponse(
                description="Issue or Project or Workspace not found",
                examples=[
                    OpenApiExample(
                        name="Workspace not found",
                        value={"error": "Workspace not found"},
                    ),
                    OpenApiExample(name="Project not found", value={"error": "Project not found"}),
                    OpenApiExample(name="Issue not found", value={"error": "Issue not found"}),
                ],
            ),
        },
    )
    def post(self, request, slug, project_id, issue_id):
        """Create work item attachment

        Generate presigned URL for uploading file attachments to a work item.
        Validates file type and size before creating the attachment record.
        """
        issue = Issue.objects.get(pk=issue_id, workspace__slug=slug, project_id=project_id)
        # if the user is creator or admin,member then allow the upload
        if not user_has_issue_permission(
            request.user.id,
            project_id=project_id,
            issue=issue,
            allowed_roles=[ROLE.ADMIN.value, ROLE.MEMBER.value, ROLE.GUEST.value],
            allow_creator=True,
        ):
            return Response(
                {"error": "You are not allowed to upload this attachment"},
                status=status.HTTP_403_FORBIDDEN,
            )

        name = request.data.get("name")
        type = request.data.get("type", False)
        size = request.data.get("size")
        external_id = request.data.get("external_id")
        external_source = request.data.get("external_source")

        # Check if the request is valid
        if not name or not size:
            return Response(
                {"error": "Invalid request.", "status": False},
                status=status.HTTP_400_BAD_REQUEST,
            )

        size_limit = min(size, settings.FILE_SIZE_LIMIT)

        if not type or type not in settings.ATTACHMENT_MIME_TYPES:
            return Response(
                {"error": "Invalid file type.", "status": False},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Get the workspace
        workspace = Workspace.objects.get(slug=slug)

        # asset key
        asset_key = f"{workspace.id}/{uuid.uuid4().hex}-{name}"

        if (
            request.data.get("external_id")
            and request.data.get("external_source")
            and FileAsset.objects.filter(
                project_id=project_id,
                workspace__slug=slug,
                external_source=request.data.get("external_source"),
                external_id=request.data.get("external_id"),
                issue_id=issue_id,
                entity_type=FileAsset.EntityTypeContext.ISSUE_ATTACHMENT,
            ).exists()
        ):
            asset = FileAsset.objects.filter(
                project_id=project_id,
                workspace__slug=slug,
                external_source=request.data.get("external_source"),
                external_id=request.data.get("external_id"),
                issue_id=issue_id,
                entity_type=FileAsset.EntityTypeContext.ISSUE_ATTACHMENT,
            ).first()
            return Response(
                {
                    "error": "Issue with the same external id and external source already exists",
                    "id": str(asset.id),
                },
                status=status.HTTP_409_CONFLICT,
            )

        # Create a File Asset
        asset = FileAsset.objects.create(
            attributes={"name": name, "type": type, "size": size_limit},
            asset=asset_key,
            size=size_limit,
            workspace_id=workspace.id,
            created_by=request.user,
            issue_id=issue_id,
            project_id=project_id,
            entity_type=FileAsset.EntityTypeContext.ISSUE_ATTACHMENT,
            external_id=external_id,
            external_source=external_source,
        )

        # Get the presigned URL
        storage = S3Storage(request=request)
        # Generate a presigned URL to share an S3 object
        presigned_url = storage.generate_presigned_post(object_name=asset_key, file_type=type, file_size=size_limit)
        # Return the presigned URL
        return Response(
            {
                "upload_data": presigned_url,
                "asset_id": str(asset.id),
                "attachment": IssueAttachmentSerializer(asset).data,
                "asset_url": asset.asset_url,
            },
            status=status.HTTP_200_OK,
        )

    @issue_attachment_docs(
        operation_id="list_work_item_attachments",
        description="Retrieve all attachments for a work item.",
        parameters=[
            ISSUE_ID_PARAMETER,
        ],
        responses={
            200: OpenApiResponse(
                description="Work item attachment",
                response=IssueAttachmentSerializer,
                examples=[ISSUE_ATTACHMENT_EXAMPLE],
            ),
            400: INVALID_REQUEST_RESPONSE,
            404: ATTACHMENT_NOT_FOUND_RESPONSE,
        },
    )
    def get(self, request, slug, project_id, issue_id):
        """List issue attachments

        List all attachments for an issue.
        """
        # Get all the attachments
        issue_attachments = FileAsset.objects.filter(
            issue_id=issue_id,
            entity_type=FileAsset.EntityTypeContext.ISSUE_ATTACHMENT,
            workspace__slug=slug,
            project_id=project_id,
            is_uploaded=True,
        )
        # Serialize the attachments
        serializer = IssueAttachmentSerializer(issue_attachments, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class IssueAttachmentDetailAPIEndpoint(BaseAPIView):
    """Issue Attachment Detail Endpoint"""

    serializer_class = IssueAttachmentSerializer
    model = FileAsset
    use_read_replica = True

    @issue_attachment_docs(
        operation_id="delete_work_item_attachment",
        description="Permanently remove an attachment from a work item. Records deletion activity for audit purposes.",
        parameters=[
            ATTACHMENT_ID_PARAMETER,
        ],
        responses={
            204: OpenApiResponse(description="Work item attachment deleted successfully"),
            404: ATTACHMENT_NOT_FOUND_RESPONSE,
        },
    )
    def delete(self, request, slug, project_id, issue_id, pk):
        """Delete work item attachment

        Soft delete an attachment from a work item by marking it as deleted.
        Records deletion activity and triggers metadata cleanup.
        """
        issue = Issue.objects.get(pk=issue_id, workspace__slug=slug, project_id=project_id)
        # if the request user is creator or admin then delete the attachment
        if not user_has_issue_permission(
            request.user.id,
            project_id=project_id,
            issue=issue,
            allowed_roles=[ROLE.ADMIN.value, ROLE.MEMBER.value, ROLE.GUEST.value],
            allow_creator=True,
        ):
            return Response(
                {"error": "You are not allowed to delete this attachment"},
                status=status.HTTP_403_FORBIDDEN,
            )

        issue_attachment = FileAsset.objects.get(pk=pk, workspace__slug=slug, project_id=project_id)
        issue_attachment.is_deleted = True
        issue_attachment.deleted_at = timezone.now()
        issue_attachment.save()

        issue_activity.delay(
            type="attachment.activity.deleted",
            requested_data=None,
            actor_id=str(self.request.user.id),
            issue_id=str(issue_id),
            project_id=str(project_id),
            current_instance=None,
            epoch=int(timezone.now().timestamp()),
            notification=True,
            origin=base_host(request=request, is_app=True),
        )

        # Get the storage metadata
        if not issue_attachment.storage_metadata:
            get_asset_object_metadata.delay(str(issue_attachment.id))
        issue_attachment.save()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @issue_attachment_docs(
        operation_id="retrieve_work_item_attachment",
        description="Download attachment file. Returns a redirect to the presigned download URL.",
        parameters=[
            ATTACHMENT_ID_PARAMETER,
        ],
        responses={
            302: OpenApiResponse(
                description="Redirect to presigned download URL",
            ),
            400: OpenApiResponse(
                description="Asset not uploaded",
                response={
                    "type": "object",
                    "properties": {
                        "error": {
                            "type": "string",
                            "description": "Error message",
                            "example": "The asset is not uploaded.",
                        },
                        "status": {
                            "type": "boolean",
                            "description": "Request status",
                            "example": False,
                        },
                    },
                },
                examples=[ISSUE_ATTACHMENT_NOT_UPLOADED_EXAMPLE],
            ),
            404: ATTACHMENT_NOT_FOUND_RESPONSE,
        },
    )
    def get(self, request, slug, project_id, issue_id, pk):
        """Retrieve work item attachment

        Retrieve details of a specific attachment.
        """
        # if the user is part of the project then allow the download
        if not user_has_issue_permission(
            request.user.id,
            project_id=project_id,
            issue=None,
            allowed_roles=None,
            allow_creator=False,
        ):
            return Response(
                {"error": "You are not allowed to download this attachment"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Get the asset
        asset = FileAsset.objects.get(id=pk, workspace__slug=slug, project_id=project_id)

        # Check if the asset is uploaded
        if not asset.is_uploaded:
            return Response(
                {"error": "The asset is not uploaded.", "status": False},
                status=status.HTTP_400_BAD_REQUEST,
            )

        storage = S3Storage(request=request)
        presigned_url = storage.generate_presigned_url(
            object_name=asset.asset.name,
            disposition="attachment",
            filename=asset.attributes.get("name"),
        )
        return HttpResponseRedirect(presigned_url)

    @issue_attachment_docs(
        operation_id="upload_work_item_attachment",
        description="Mark an attachment as uploaded after successful file transfer to storage.",
        parameters=[
            ATTACHMENT_ID_PARAMETER,
        ],
        request=OpenApiRequest(
            request={
                "application/json": {
                    "type": "object",
                    "properties": {
                        "is_uploaded": {
                            "type": "boolean",
                            "description": "Mark attachment as uploaded",
                        }
                    },
                }
            },
            examples=[ATTACHMENT_UPLOAD_CONFIRM_EXAMPLE],
        ),
        responses={
            204: OpenApiResponse(description="Work item attachment uploaded successfully"),
            400: INVALID_REQUEST_RESPONSE,
            404: ATTACHMENT_NOT_FOUND_RESPONSE,
        },
    )
    def patch(self, request, slug, project_id, issue_id, pk):
        """Confirm attachment upload

        Mark an attachment as uploaded after successful file transfer to storage.
        Triggers activity logging and metadata extraction.
        """

        issue = Issue.objects.get(pk=issue_id, workspace__slug=slug, project_id=project_id)
        # if the user is creator or admin then allow the upload
        if not user_has_issue_permission(
            request.user.id,
            project_id=project_id,
            issue=issue,
            allowed_roles=[ROLE.ADMIN.value, ROLE.MEMBER.value, ROLE.GUEST.value],
            allow_creator=True,
        ):
            return Response(
                {"error": "You are not allowed to upload this attachment"},
                status=status.HTTP_403_FORBIDDEN,
            )

        issue_attachment = FileAsset.objects.get(pk=pk, workspace__slug=slug, project_id=project_id)
        serializer = IssueAttachmentSerializer(issue_attachment)

        # Send this activity only if the attachment is not uploaded before
        if not issue_attachment.is_uploaded:
            issue_activity.delay(
                type="attachment.activity.created",
                requested_data=None,
                actor_id=str(self.request.user.id),
                issue_id=str(self.kwargs.get("issue_id", None)),
                project_id=str(self.kwargs.get("project_id", None)),
                current_instance=json.dumps(serializer.data, cls=DjangoJSONEncoder),
                epoch=int(timezone.now().timestamp()),
                notification=True,
                origin=base_host(request=request, is_app=True),
            )

            # Update the attachment
            issue_attachment.is_uploaded = True
            issue_attachment.created_by = request.user

        # Get the storage metadata
        if not issue_attachment.storage_metadata:
            get_asset_object_metadata.delay(str(issue_attachment.id))
        issue_attachment.save()
        return Response(status=status.HTTP_204_NO_CONTENT)


class IssueSearchEndpoint(BaseAPIView):
    """Endpoint to search across multiple fields in the issues"""

    use_read_replica = True

    @extend_schema(
        operation_id="search_work_items",
        tags=["Work Items"],
        description="Perform semantic search across issue names, sequence IDs, and project identifiers.",
        parameters=[
            WORKSPACE_SLUG_PARAMETER,
            SEARCH_PARAMETER_REQUIRED,
            LIMIT_PARAMETER,
            WORKSPACE_SEARCH_PARAMETER,
            PROJECT_ID_QUERY_PARAMETER,
        ],
        responses={
            200: OpenApiResponse(
                description="Work item search results",
                response=IssueSearchSerializer,
                examples=[ISSUE_SEARCH_EXAMPLE],
            ),
            400: BAD_SEARCH_REQUEST_RESPONSE,
            401: UNAUTHORIZED_RESPONSE,
            403: FORBIDDEN_RESPONSE,
            404: WORKSPACE_NOT_FOUND_RESPONSE,
        },
    )
    def get(self, request, slug):
        """Search work items

        Perform semantic search across work item names, sequence IDs, and project identifiers.
        Supports workspace-wide or project-specific search with configurable result limits.
        """
        query = request.query_params.get("search", False)
        limit = request.query_params.get("limit", 10)
        workspace_search = request.query_params.get("workspace_search", "false")
        project_id = request.query_params.get("project_id", False)

        if not query:
            return Response({"issues": []}, status=status.HTTP_200_OK)

        # Build search query
        fields = ["name", "sequence_id", "project__identifier"]
        q = Q()
        for field in fields:
            if field == "sequence_id":
                # Match whole integers only (exclude decimal numbers)
                sequences = re.findall(r"\b\d+\b", query)
                for sequence_id in sequences:
                    q |= Q(**{"sequence_id": sequence_id})
            else:
                q |= Q(**{f"{field}__icontains": query})

        # Filter issues
        issues = Issue.issue_objects.filter(
            q,
            project_id__in=projects_for_user(self.request.user, self.kwargs.get("slug")).values("pk"),
            project__archived_at__isnull=True,
            workspace__slug=slug,
        )

        # Apply project filter if not searching across workspace
        if workspace_search == "false" and project_id:
            issues = issues.filter(project_id=project_id)

        # Get results
        issue_results = issues.distinct().values(
            "name",
            "id",
            "sequence_id",
            "project__identifier",
            "project_id",
            "workspace__slug",
        )[: int(limit)]

        return Response({"issues": issue_results}, status=status.HTTP_200_OK)
