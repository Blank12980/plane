# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import pytest
from rest_framework import serializers

from plane.api.serializers.issue import IssueCommentCreateSerializer
from plane.app.serializers.issue import IssueCommentSerializer
from plane.utils.content_validator import MAX_SIZE


@pytest.mark.unit
@pytest.mark.parametrize("serializer_cls", [IssueCommentSerializer, IssueCommentCreateSerializer])
def test_validate_comment_html_returns_sanitized_string(serializer_cls):
    serializer = serializer_cls()
    result = serializer.validate_comment_html("<p>Привет</p><script>alert(1)</script>")
    assert isinstance(result, str)
    assert result == "<p>Привет</p>"


@pytest.mark.unit
@pytest.mark.parametrize("serializer_cls", [IssueCommentSerializer, IssueCommentCreateSerializer])
def test_validate_comment_html_empty_passes_through(serializer_cls):
    serializer = serializer_cls()
    assert serializer.validate_comment_html("") == ""


@pytest.mark.unit
@pytest.mark.parametrize("serializer_cls", [IssueCommentSerializer, IssueCommentCreateSerializer])
def test_validate_comment_html_rejects_oversized_html(serializer_cls):
    serializer = serializer_cls()
    oversized = "<p>" + ("a" * (MAX_SIZE + 10)) + "</p>"
    with pytest.raises(serializers.ValidationError):
        serializer.validate_comment_html(oversized)
