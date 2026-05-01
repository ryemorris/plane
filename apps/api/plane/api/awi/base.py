# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import uuid

from django.utils import timezone

from rest_framework import status
from rest_framework.response import Response

from plane.api.views.base import BaseAPIView
from plane.app.permissions import ProjectEntityPermission


class BaseAWIView(BaseAPIView):
    """
    Base view for all AWI (Agentic Web Interface) operations.

    Extends BaseAPIView to inherit API key authentication, rate limiting,
    timezone handling, and error handling. Adds structured response envelope
    for agent-optimized feedback.
    """

    permission_classes = [ProjectEntityPermission]
    operation_name = None

    def awi_response(
        self,
        *,
        status_code=status.HTTP_200_OK,
        state_before=None,
        state_after=None,
        changes=None,
        next_actions=None,
        errors=None,
    ):
        envelope = {
            "operation": self.operation_name,
            "status": self._derive_status(errors),
            "state_before": state_before,
            "state_after": state_after,
            "changes": changes or [],
            "metadata": {
                "operation_id": f"op_{uuid.uuid4().hex[:12]}",
                "timestamp": timezone.now().isoformat(),
                "rate_limit_remaining": self.request.META.get(
                    "X-RateLimit-Remaining"
                ),
            },
            "next_actions": next_actions or [],
            "errors": errors or [],
        }
        return Response(envelope, status=status_code)

    def awi_error(self, errors, status_code=status.HTTP_400_BAD_REQUEST):
        return self.awi_response(
            status_code=status_code,
            errors=errors,
        )

    def _derive_status(self, errors):
        if not errors:
            return "success"
        return "error"

    def build_error(self, field, code, message, valid_values=None):
        error = {
            "field": field,
            "code": code,
            "message": message,
        }
        if valid_values is not None:
            error["valid_values"] = valid_values
        return error

    def build_next_action(self, operation, description, endpoint=None, params=None):
        action = {
            "operation": operation,
            "description": description,
        }
        if endpoint:
            action["endpoint"] = endpoint
        if params:
            action["params"] = params
        return action
