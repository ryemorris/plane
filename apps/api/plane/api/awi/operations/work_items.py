# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import json

from django.core.serializers.json import DjangoJSONEncoder
from django.db import IntegrityError, transaction
from django.utils import timezone

from rest_framework import status

from plane.api.awi.base import BaseAWIView
from plane.api.awi.serializers.work_items import (
    BulkUpdateWorkItemsInputSerializer,
    CreateWorkItemInputSerializer,
)
from plane.bgtasks.issue_activities_task import issue_activity
from plane.bgtasks.webhook_task import model_activity
from plane.db.models import (
    Cycle,
    CycleIssue,
    Issue,
    IssueAssignee,
    IssueLabel,
    IssueType,
    Label,
    Module,
    ModuleIssue,
    Project,
    ProjectMember,
    State,
)
from plane.utils.host import base_host


class CreateWorkItemOperation(BaseAWIView):
    operation_name = "create_work_item"

    def post(self, request, slug, project_id):
        serializer = CreateWorkItemInputSerializer(data=request.data)
        if not serializer.is_valid():
            errors = []
            for field, msgs in serializer.errors.items():
                errors.append(
                    self.build_error(field, "VALIDATION_ERROR", str(msgs[0]))
                )
            return self.awi_error(errors)

        data = serializer.validated_data
        project = Project.objects.filter(
            pk=project_id, workspace__slug=slug
        ).first()
        if not project:
            return self.awi_error(
                [self.build_error("project_id", "NOT_FOUND", "Project not found")],
                status_code=status.HTTP_404_NOT_FOUND,
            )

        state_id = data.get("state_id")
        if state_id:
            if not State.objects.filter(
                pk=state_id, project_id=project_id
            ).exists():
                valid_states = list(
                    State.objects.filter(project_id=project_id).values(
                        "id", "name", "group"
                    )
                )
                return self.awi_error(
                    [
                        self.build_error(
                            "state_id",
                            "INVALID_VALUE",
                            f"State '{state_id}' does not exist in this project",
                            valid_values=valid_states,
                        )
                    ]
                )

        cycle_id = data.get("cycle_id")
        if cycle_id:
            if not Cycle.objects.filter(
                pk=cycle_id, project_id=project_id, workspace__slug=slug
            ).exists():
                valid_cycles = list(
                    Cycle.objects.filter(
                        project_id=project_id, workspace__slug=slug
                    ).values("id", "name", "start_date", "end_date")
                )
                return self.awi_error(
                    [
                        self.build_error(
                            "cycle_id",
                            "INVALID_VALUE",
                            f"Cycle '{cycle_id}' does not exist in this project",
                            valid_values=valid_cycles,
                        )
                    ]
                )

        module_ids_input = data.get("module_ids", [])
        if module_ids_input:
            valid_module_pks = set(
                str(mid) for mid in Module.objects.filter(
                    pk__in=module_ids_input,
                    project_id=project_id,
                    workspace__slug=slug,
                ).values_list("id", flat=True)
            )
            invalid_modules = [
                str(m) for m in module_ids_input
                if str(m) not in valid_module_pks
            ]
            if invalid_modules:
                valid_modules = list(
                    Module.objects.filter(
                        project_id=project_id, workspace__slug=slug
                    ).values("id", "name", "status")
                )
                return self.awi_error(
                    [
                        self.build_error(
                            "module_ids",
                            "INVALID_VALUE",
                            f"Modules not found: {', '.join(invalid_modules)}",
                            valid_values=valid_modules,
                        )
                    ]
                )

        try:
            with transaction.atomic():
                issue, assigned_assignees, assigned_labels = self._create_issue(
                    request, project, data
                )
                assigned_cycle_id = self._assign_to_cycle(project, issue, data)
                assigned_module_ids = self._assign_to_modules(project, issue, data)
        except IntegrityError:
            return self.awi_error(
                [self.build_error("issue", "INTEGRITY_ERROR", "The payload is not valid")]
            )

        issue_activity.delay(
            type="issue.activity.created",
            requested_data=json.dumps(request.data, cls=DjangoJSONEncoder),
            actor_id=str(request.user.id),
            issue_id=str(issue.id),
            project_id=str(project_id),
            current_instance=None,
            epoch=int(timezone.now().timestamp()),
        )

        model_activity.delay(
            model_name="issue",
            model_id=str(issue.id),
            requested_data=request.data,
            current_instance=None,
            actor_id=request.user.id,
            slug=slug,
            origin=base_host(request=request, is_app=True),
        )

        state_after = {
            "id": str(issue.id),
            "sequence_id": issue.sequence_id,
            "name": issue.name,
            "state_id": str(issue.state_id),
            "priority": issue.priority,
            "assignee_ids": [str(a) for a in assigned_assignees],
            "label_ids": [str(l) for l in assigned_labels],
            "cycle_id": str(assigned_cycle_id) if assigned_cycle_id else None,
            "module_ids": [str(m) for m in assigned_module_ids],
        }

        next_actions = []
        if not assigned_cycle_id:
            next_actions.append(
                self.build_next_action(
                    "add_to_cycle",
                    "Assign this work item to an active cycle",
                    endpoint=f"/api/v1/workspaces/{slug}/projects/{project_id}/cycles/{{cycle_id}}/cycle-issues/",
                )
            )
        next_actions.append(
            self.build_next_action(
                "create_work_item",
                "Create another work item in this project",
            )
        )

        return self.awi_response(
            status_code=status.HTTP_201_CREATED,
            state_after=state_after,
            changes=[{"field": "created", "value": str(issue.id)}],
            next_actions=next_actions,
        )

    def _create_issue(self, request, project, data):
        issue_type = IssueType.objects.filter(
            project_issue_types__project_id=project.id, is_default=True
        ).first()

        issue_kwargs = {
            "name": data["name"],
            "project_id": project.id,
            "workspace_id": project.workspace_id,
            "created_by": request.user,
            "updated_by": request.user,
            "type": issue_type,
        }
        if data.get("description_html"):
            issue_kwargs["description_html"] = data["description_html"]
        if data.get("state_id"):
            issue_kwargs["state_id"] = data["state_id"]
        if data.get("priority"):
            issue_kwargs["priority"] = data["priority"]
        if data.get("parent_id"):
            issue_kwargs["parent_id"] = data["parent_id"]
        if data.get("start_date"):
            issue_kwargs["start_date"] = data["start_date"]
        if data.get("target_date"):
            issue_kwargs["target_date"] = data["target_date"]

        issue = Issue.objects.create(**issue_kwargs)

        assigned_assignees = []
        assignee_ids = data.get("assignee_ids", [])
        if assignee_ids:
            valid_members = list(ProjectMember.objects.filter(
                project_id=project.id,
                is_active=True,
                role__gte=15,
                member_id__in=assignee_ids,
            ).values_list("member_id", flat=True))
            IssueAssignee.objects.bulk_create(
                [
                    IssueAssignee(
                        assignee_id=mid,
                        issue=issue,
                        project_id=project.id,
                        workspace_id=project.workspace_id,
                        created_by=request.user,
                        updated_by=request.user,
                    )
                    for mid in valid_members
                ],
                batch_size=10,
                ignore_conflicts=True,
            )
            assigned_assignees = valid_members
        elif project.default_assignee_id:
            if ProjectMember.objects.filter(
                member_id=project.default_assignee_id,
                project_id=project.id,
                role__gte=15,
                is_active=True,
            ).exists():
                IssueAssignee.objects.create(
                    assignee_id=project.default_assignee_id,
                    issue=issue,
                    project_id=project.id,
                    workspace_id=project.workspace_id,
                    created_by=request.user,
                    updated_by=request.user,
                )
                assigned_assignees = [project.default_assignee_id]

        assigned_labels = []
        label_ids = data.get("label_ids", [])
        if label_ids:
            valid_labels = list(Label.objects.filter(
                project_id=project.id, id__in=label_ids
            ).values_list("id", flat=True))
            IssueLabel.objects.bulk_create(
                [
                    IssueLabel(
                        label_id=lid,
                        issue=issue,
                        project_id=project.id,
                        workspace_id=project.workspace_id,
                        created_by=request.user,
                        updated_by=request.user,
                    )
                    for lid in valid_labels
                ],
                batch_size=10,
                ignore_conflicts=True,
            )
            assigned_labels = valid_labels

        return issue, assigned_assignees, assigned_labels

    def _assign_to_cycle(self, project, issue, data):
        cycle_id = data.get("cycle_id")
        if not cycle_id:
            return None

        CycleIssue.objects.create(
            project_id=project.id,
            workspace_id=project.workspace_id,
            cycle_id=cycle_id,
            issue=issue,
        )
        return cycle_id

    def _assign_to_modules(self, project, issue, data):
        module_ids = data.get("module_ids", [])
        if not module_ids:
            return []

        ModuleIssue.objects.bulk_create(
            [
                ModuleIssue(
                    project_id=project.id,
                    workspace_id=project.workspace_id,
                    module_id=mid,
                    issue=issue,
                )
                for mid in module_ids
            ],
            batch_size=10,
            ignore_conflicts=True,
        )
        return module_ids


class BulkUpdateWorkItemsOperation(BaseAWIView):
    operation_name = "bulk_update_work_items"

    def post(self, request, slug, project_id):
        serializer = BulkUpdateWorkItemsInputSerializer(data=request.data)
        if not serializer.is_valid():
            errors = []
            for field, msgs in serializer.errors.items():
                errors.append(
                    self.build_error(field, "VALIDATION_ERROR", str(msgs[0]))
                )
            return self.awi_error(errors)

        data = serializer.validated_data
        work_item_ids = data["work_item_ids"]
        updates = data["updates"]

        issues = Issue.objects.filter(
            id__in=work_item_ids,
            project_id=project_id,
            workspace__slug=slug,
        )

        found_ids = set(str(i.id) for i in issues)
        missing_ids = [
            str(wid)
            for wid in work_item_ids
            if str(wid) not in found_ids
        ]

        if missing_ids:
            return self.awi_error(
                [
                    self.build_error(
                        "work_item_ids",
                        "NOT_FOUND",
                        f"Work items not found: {', '.join(missing_ids)}",
                    )
                ],
                status_code=status.HTTP_404_NOT_FOUND,
            )

        if "state_id" in updates:
            if not State.objects.filter(
                pk=updates["state_id"], project_id=project_id
            ).exists():
                valid_states = list(
                    State.objects.filter(project_id=project_id).values(
                        "id", "name", "group"
                    )
                )
                return self.awi_error(
                    [
                        self.build_error(
                            "state_id",
                            "INVALID_VALUE",
                            f"State '{updates['state_id']}' does not exist",
                            valid_values=valid_states,
                        )
                    ]
                )

        state_before = list(
            issues.values("id", "state_id", "priority", "start_date", "target_date")
        )

        update_fields = []
        for issue in issues:
            for field, value in updates.items():
                setattr(issue, field, value)
            issue.updated_by = request.user
            issue.updated_at = timezone.now()
            update_fields.append(issue)

        field_names = list(updates.keys()) + ["updated_by", "updated_at"]
        Issue.objects.bulk_update(update_fields, field_names, batch_size=50)

        state_after = list(
            Issue.objects.filter(id__in=work_item_ids).values(
                "id", "state_id", "priority", "start_date", "target_date"
            )
        )

        changes = []
        for field in updates.keys():
            changes.append(
                {
                    "field": field,
                    "new": str(updates[field]),
                    "affected_count": len(work_item_ids),
                }
            )

        for issue_id in work_item_ids:
            issue_activity.delay(
                type="issue.activity.updated",
                requested_data=json.dumps(updates, cls=DjangoJSONEncoder),
                actor_id=str(request.user.id),
                issue_id=str(issue_id),
                project_id=str(project_id),
                current_instance=None,
                epoch=int(timezone.now().timestamp()),
            )

        return self.awi_response(
            state_before=state_before,
            state_after=state_after,
            changes=changes,
            next_actions=[
                self.build_next_action(
                    "sprint_status",
                    "Check sprint health after updates",
                ),
            ],
        )
