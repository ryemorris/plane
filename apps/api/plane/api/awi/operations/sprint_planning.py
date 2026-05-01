# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.db.models import Count, Q
from django.utils import timezone

from rest_framework import status

from plane.api.awi.base import BaseAWIView
from plane.db.models import Cycle, CycleIssue


class SprintStatusOperation(BaseAWIView):
    operation_name = "sprint_status"

    def get(self, request, slug, project_id, cycle_id):
        cycle = (
            Cycle.objects.filter(
                workspace__slug=slug,
                project_id=project_id,
                pk=cycle_id,
            )
            .annotate(
                total_issues=Count(
                    "issue_cycle",
                    filter=Q(
                        issue_cycle__issue__archived_at__isnull=True,
                        issue_cycle__issue__is_draft=False,
                        issue_cycle__deleted_at__isnull=True,
                    ),
                ),
                completed_issues=Count(
                    "issue_cycle__issue__state__group",
                    filter=Q(
                        issue_cycle__issue__state__group="completed",
                        issue_cycle__issue__archived_at__isnull=True,
                        issue_cycle__issue__is_draft=False,
                        issue_cycle__deleted_at__isnull=True,
                    ),
                ),
                cancelled_issues=Count(
                    "issue_cycle__issue__state__group",
                    filter=Q(
                        issue_cycle__issue__state__group="cancelled",
                        issue_cycle__issue__archived_at__isnull=True,
                        issue_cycle__issue__is_draft=False,
                        issue_cycle__deleted_at__isnull=True,
                    ),
                ),
                started_issues=Count(
                    "issue_cycle__issue__state__group",
                    filter=Q(
                        issue_cycle__issue__state__group="started",
                        issue_cycle__issue__archived_at__isnull=True,
                        issue_cycle__issue__is_draft=False,
                        issue_cycle__deleted_at__isnull=True,
                    ),
                ),
                unstarted_issues=Count(
                    "issue_cycle__issue__state__group",
                    filter=Q(
                        issue_cycle__issue__state__group="unstarted",
                        issue_cycle__issue__archived_at__isnull=True,
                        issue_cycle__issue__is_draft=False,
                        issue_cycle__deleted_at__isnull=True,
                    ),
                ),
                backlog_issues=Count(
                    "issue_cycle__issue__state__group",
                    filter=Q(
                        issue_cycle__issue__state__group="backlog",
                        issue_cycle__issue__archived_at__isnull=True,
                        issue_cycle__issue__is_draft=False,
                        issue_cycle__deleted_at__isnull=True,
                    ),
                ),
            )
            .first()
        )

        if not cycle:
            return self.awi_error(
                [self.build_error("cycle_id", "NOT_FOUND", "Cycle not found")],
                status_code=status.HTTP_404_NOT_FOUND,
            )

        total = cycle.total_issues
        completed = cycle.completed_issues
        completion_pct = round((completed / total) * 100, 1) if total > 0 else 0.0

        days_remaining = None
        if cycle.end_date:
            delta = cycle.end_date - timezone.now()
            days_remaining = max(delta.days, 0)

        state_after = {
            "cycle_id": str(cycle.id),
            "cycle_name": cycle.name,
            "start_date": str(cycle.start_date) if cycle.start_date else None,
            "end_date": str(cycle.end_date) if cycle.end_date else None,
            "days_remaining": days_remaining,
            "issue_counts": {
                "total": total,
                "completed": completed,
                "cancelled": cycle.cancelled_issues,
                "started": cycle.started_issues,
                "unstarted": cycle.unstarted_issues,
                "backlog": cycle.backlog_issues,
            },
            "completion_percentage": completion_pct,
        }

        next_actions = []
        if cycle.backlog_issues > 0 or cycle.unstarted_issues > 0:
            next_actions.append(
                self.build_next_action(
                    "bulk_update_work_items",
                    f"{cycle.backlog_issues + cycle.unstarted_issues} items not yet started",
                    endpoint=f"/api/v1/workspaces/{slug}/projects/{project_id}/awi/work-items/bulk-update",
                )
            )

        return self.awi_response(
            state_after=state_after,
            next_actions=next_actions,
        )
