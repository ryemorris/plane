# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from plane.api.views.base import BaseAPIView
from plane.db.models import (
    Cycle,
    Label,
    Module,
    ProjectMember,
    State,
)

from .metadata import AWI_VERSION, get_all_operations, get_operation_metadata


class AWIDiscoveryEndpoint(BaseAPIView):
    """
    Lists all available AWI operations with their static metadata.

    Agents call this once per session to learn what operations are available,
    what parameters they accept, and what types/constraints apply.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(
            {
                "version": AWI_VERSION,
                "operations": get_all_operations(),
            },
            status=status.HTTP_200_OK,
        )


class AWIOperationMetadataEndpoint(BaseAPIView):
    """
    Returns metadata for a single operation.

    When called with ?slug=<workspace>&project_id=<uuid>, resolves
    live valid values from the database so agents don't need separate
    discovery calls for states, labels, members, cycles, and modules.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, operation):
        op_meta = get_operation_metadata(operation)
        if not op_meta:
            return Response(
                {"error": f"Unknown operation: {operation}"},
                status=status.HTTP_404_NOT_FOUND,
            )

        slug = request.GET.get("slug")
        project_id = request.GET.get("project_id")

        operation_params = op_meta["toolset"].get("params", {})

        if not slug or not project_id:
            return Response(
                {
                    "operation": operation,
                    **op_meta,
                    "resolved_params": None,
                    "hint": "Add ?slug=<workspace_slug>&project_id=<uuid> to resolve live valid values.",
                },
                status=status.HTTP_200_OK,
            )

        resolved = self._resolve_params(slug, project_id, operation_params)
        return Response(
            {
                "operation": operation,
                **op_meta,
                "resolved_params": resolved,
            },
            status=status.HTTP_200_OK,
        )

    def _resolve_params(self, slug, project_id, operation_params):
        resolved = {}

        if "state_id" in operation_params:
            resolved["state_id"] = {
                "valid_values": list(
                    State.objects.filter(
                        workspace__slug=slug,
                        project_id=project_id,
                    ).values("id", "name", "group", "color", "default")
                ),
            }

        if "assignee_ids" in operation_params:
            members = (
                ProjectMember.objects.filter(
                    workspace__slug=slug,
                    project_id=project_id,
                    is_active=True,
                )
                .select_related("member")
                .values(
                    "member__id",
                    "member__display_name",
                    "member__first_name",
                    "member__last_name",
                    "role",
                )
            )
            resolved["assignee_ids"] = {
                "valid_values": [
                    {
                        "id": str(m["member__id"]),
                        "display_name": m["member__display_name"]
                        or f"{m['member__first_name']} {m['member__last_name']}",
                        "role": m["role"],
                    }
                    for m in members
                ],
            }

        if "label_ids" in operation_params:
            resolved["label_ids"] = {
                "valid_values": list(
                    Label.objects.filter(
                        workspace__slug=slug,
                        project_id=project_id,
                    ).values("id", "name", "color")
                ),
            }

        if "cycle_id" in operation_params:
            resolved["cycle_id"] = {
                "valid_values": list(
                    Cycle.objects.filter(
                        workspace__slug=slug,
                        project_id=project_id,
                    ).values("id", "name", "start_date", "end_date")
                ),
            }

        if "module_ids" in operation_params:
            resolved["module_ids"] = {
                "valid_values": list(
                    Module.objects.filter(
                        workspace__slug=slug,
                        project_id=project_id,
                    ).values("id", "name", "status", "start_date", "target_date")
                ),
            }

        return resolved
