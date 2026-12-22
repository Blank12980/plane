# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import uuid
from itertools import groupby
from collections import defaultdict

# Django imports
from django.db import transaction
from django.db.models import Count, Q
from django.db.utils import IntegrityError

# Third party imports
from rest_framework.response import Response
from rest_framework import status

# Module imports
from .. import BaseViewSet, BaseAPIView
from plane.app.serializers import StateSerializer
from plane.app.permissions import ROLE, allow_permission
from plane.db.models import DraftIssue, Issue, Project, State, StateGroup
from plane.utils.cache import invalidate_cache
from plane.utils.project_access import projects_for_user
from plane.utils.status_model import copy_states_between_projects, migrate_project_to_default_status_model


class StateViewSet(BaseViewSet):
    serializer_class = StateSerializer
    model = State

    def get_queryset(self):
        return self.filter_queryset(
            super()
            .get_queryset()
            .filter(workspace__slug=self.kwargs.get("slug"))
            .filter(project_id=self.kwargs.get("project_id"))
            .filter(
                project_id__in=projects_for_user(self.request.user, self.kwargs.get("slug")).values("pk"),
                project__archived_at__isnull=True,
            )
            .filter(is_triage=False)
            .annotate(
                issue_count=Count(
                    "state_issue",
                    filter=Q(state_issue__deleted_at__isnull=True, state_issue__archived_at__isnull=True),
                    distinct=True,
                )
            )
            .select_related("project")
            .select_related("workspace")
            .distinct()
        )

    @invalidate_cache(path="workspaces/:slug/states/", url_params=True, user=False)
    @allow_permission([ROLE.ADMIN])
    def create(self, request, slug, project_id):
        try:
            serializer = StateSerializer(data=request.data)
            if serializer.is_valid():
                serializer.save(project_id=project_id)
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except IntegrityError as e:
            if "already exists" in str(e):
                return Response(
                    {"name": "The state name is already taken"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            raise

    @invalidate_cache(path="workspaces/:slug/states/", url_params=True, user=False)
    @allow_permission([ROLE.ADMIN])
    def partial_update(self, request, slug, project_id, pk):
        try:
            state = State.objects.get(pk=pk, project_id=project_id, workspace__slug=slug, is_triage=False)
            if request.data.get("group") == StateGroup.TRIAGE.value:
                return Response(
                    {"group": "Cannot move a state to triage"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            serializer = StateSerializer(state, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save()
                refreshed = self.get_queryset().filter(pk=state.pk).first() or state
                return Response(StateSerializer(refreshed).data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except State.DoesNotExist:
            return Response({"error": "State not found"}, status=status.HTTP_404_NOT_FOUND)
        except IntegrityError as e:
            if "already exists" in str(e):
                return Response(
                    {"name": "The state name is already taken"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            raise

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def list(self, request, slug, project_id):
        states = StateSerializer(self.get_queryset(), many=True).data

        grouped_states = defaultdict(list)
        for state in states:
            grouped_states[state["group"]].append(state)

        for group, group_states in grouped_states.items():
            count = len(group_states)

            for index, state in enumerate(group_states, start=1):
                state["order"] = index / count

        grouped = request.GET.get("grouped", False)

        if grouped == "true":
            state_dict = {}
            for key, value in groupby(
                sorted(states, key=lambda state: state["group"]),
                lambda state: state.get("group"),
            ):
                state_dict[str(key)] = list(value)
            return Response(state_dict, status=status.HTTP_200_OK)

        return Response(states, status=status.HTTP_200_OK)

    @invalidate_cache(path="workspaces/:slug/states/", url_params=True, user=False)
    @allow_permission([ROLE.ADMIN])
    def mark_as_default(self, request, slug, project_id, pk):
        # Select all the states which are marked as default
        _ = State.objects.filter(workspace__slug=slug, project_id=project_id, default=True).update(default=False)
        _ = State.objects.filter(workspace__slug=slug, project_id=project_id, pk=pk).update(default=True)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @invalidate_cache(path="workspaces/:slug/states/", url_params=True, user=False)
    @allow_permission([ROLE.ADMIN])
    def destroy(self, request, slug, project_id, pk):
        try:
            state = State.objects.get(is_triage=False, pk=pk, project_id=project_id, workspace__slug=slug)
        except State.DoesNotExist:
            return Response({"error": "State not found"}, status=status.HTTP_404_NOT_FOUND)

        if state.default:
            return Response(
                {"error": "Default state cannot be deleted"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        total_states = State.objects.filter(
            project_id=project_id,
            workspace__slug=slug,
            is_triage=False,
        ).count()
        if total_states <= 1:
            return Response(
                {"error": "В проекте должен остаться хотя бы один статус"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_replacement = request.query_params.get("replacement_state_id")
        if raw_replacement is None and isinstance(request.data, dict):
            raw_replacement = request.data.get("replacement_state_id")

        active_issues_qs = Issue.objects.filter(state_id=state.pk)
        active_drafts_qs = DraftIssue.objects.filter(state_id=state.pk)
        issue_count = active_issues_qs.count()
        draft_count = active_drafts_qs.count()

        if (issue_count > 0 or draft_count > 0) and not raw_replacement:
            return Response(
                {
                    "error": "The state is not empty, only empty states can be deleted",
                    "issue_count": issue_count,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if raw_replacement:
            try:
                replacement_uuid = uuid.UUID(str(raw_replacement))
            except (ValueError, TypeError):
                return Response(
                    {"error": "Некорректный идентификатор целевого статуса"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            replacement_state = (
                State.objects.filter(
                    pk=replacement_uuid,
                    project_id=project_id,
                    workspace__slug=slug,
                    is_triage=False,
                )
                .exclude(pk=state.pk)
                .first()
            )
            if replacement_state is None:
                return Response(
                    {"error": "Целевой статус не найден в этом проекте"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            with transaction.atomic():
                moved_count = active_issues_qs.update(state_id=replacement_state.id)
                active_drafts_qs.update(state_id=replacement_state.id)
                Project.objects.filter(pk=project_id, default_state_id=state.pk).update(
                    default_state_id=replacement_state.id
                )
                state.delete()

            return Response(
                {
                    "deleted_state_id": str(state.pk),
                    "replacement_state_id": str(replacement_state.pk),
                    "moved_issues_count": moved_count,
                },
                status=status.HTTP_200_OK,
            )

        state.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @invalidate_cache(path="workspaces/:slug/states/", url_params=True, user=False)
    @allow_permission([ROLE.ADMIN])
    def apply_default_model(self, request, slug, project_id):
        project = Project.objects.filter(
            pk=project_id,
            workspace__slug=slug,
            archived_at__isnull=True,
        ).first()
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)

        raw_migrate = request.data.get("migrate_in_progress", True) if isinstance(request.data, dict) else True
        if isinstance(raw_migrate, str):
            migrate_in_progress = raw_migrate.lower() not in ("false", "0", "no")
        else:
            migrate_in_progress = bool(raw_migrate)

        with transaction.atomic():
            migrate_project_to_default_status_model(
                project,
                migrate_in_progress=migrate_in_progress,
                rename_legacy=False,
                align_sequences=True,
            )

        states = StateSerializer(self.get_queryset(), many=True).data
        return Response(states, status=status.HTTP_200_OK)

    @invalidate_cache(path="workspaces/:slug/states/", url_params=True, user=False)
    @allow_permission([ROLE.ADMIN])
    def copy_from_project(self, request, slug, project_id):
        raw_source_id = request.data.get("source_project_id") if isinstance(request.data, dict) else None
        if not raw_source_id:
            return Response({"error": "Не указан проект-источник"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            source_uuid = uuid.UUID(str(raw_source_id))
        except (ValueError, TypeError):
            return Response(
                {"error": "Некорректный идентификатор проекта-источника"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if str(source_uuid) == str(project_id):
            return Response(
                {"error": "Нельзя скопировать статусы из того же самого проекта"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        target_project = Project.objects.filter(
            pk=project_id,
            workspace__slug=slug,
            archived_at__isnull=True,
        ).first()
        if target_project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)

        source_project = (
            projects_for_user(request.user, slug)
            .filter(pk=source_uuid, archived_at__isnull=True)
            .first()
        )
        if source_project is None:
            return Response({"error": "Проект-источник не найден или недоступен"}, status=status.HTTP_404_NOT_FOUND)

        with transaction.atomic():
            copy_states_between_projects(source_project, target_project, actor=request.user)

        states = StateSerializer(self.get_queryset(), many=True).data
        return Response(states, status=status.HTTP_200_OK)


class IntakeStateEndpoint(BaseAPIView):
    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def get(self, request, slug, project_id):
        state = State.triage_objects.filter(workspace__slug=slug, project_id=project_id).first()
        if not state:
            return Response(
                {"error": "Triage state not found"},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(StateSerializer(state).data, status=status.HTTP_200_OK)
