# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import pytest
from rest_framework import status
from unittest.mock import patch

from plane.db.models import (
    Cycle,
    Issue,
    IssueAssignee,
    IssueLabel,
    Label,
    Module,
    Project,
    ProjectMember,
    State,
    CycleIssue,
    ModuleIssue,
)
from plane.db.models.state import StateGroup


@pytest.fixture
def project(db, workspace, create_user):
    project = Project.objects.create(
        name="AWI Work Item Test Project",
        identifier="AWT",
        workspace=workspace,
        created_by=create_user,
    )
    ProjectMember.objects.create(
        project=project,
        member=create_user,
        role=20,
        is_active=True,
    )
    return project


@pytest.fixture
def default_state(db, project, create_user):
    return State.objects.create(
        name="Backlog",
        group=StateGroup.BACKLOG,
        project=project,
        workspace=project.workspace,
        color="#60646C",
        default=True,
        created_by=create_user,
        updated_by=create_user,
    )


@pytest.fixture
def started_state(db, project, create_user):
    return State.objects.create(
        name="In Progress",
        group=StateGroup.STARTED,
        project=project,
        workspace=project.workspace,
        color="#F59E0B",
        created_by=create_user,
        updated_by=create_user,
    )


@pytest.fixture
def label(db, project, create_user):
    return Label.objects.create(
        name="bug",
        color="#FF0000",
        project=project,
        workspace=project.workspace,
        created_by=create_user,
        updated_by=create_user,
    )


@pytest.fixture
def cycle(db, project, create_user):
    return Cycle.objects.create(
        name="Sprint 1",
        project=project,
        workspace=project.workspace,
        owned_by=create_user,
    )


@pytest.fixture
def module(db, project, create_user):
    return Module.objects.create(
        name="Auth Module",
        project=project,
        workspace=project.workspace,
        created_by=create_user,
        updated_by=create_user,
    )


def get_create_url(workspace_slug, project_id):
    return f"/api/v1/workspaces/{workspace_slug}/projects/{project_id}/awi/work-items/create"


def get_bulk_update_url(workspace_slug, project_id):
    return f"/api/v1/workspaces/{workspace_slug}/projects/{project_id}/awi/work-items/bulk-update"


@pytest.mark.contract
class TestCreateWorkItemOperation:

    @pytest.mark.django_db
    @patch("plane.api.awi.operations.work_items.issue_activity.delay")
    @patch("plane.api.awi.operations.work_items.model_activity.delay")
    def test_create_basic_work_item(
        self, mock_model, mock_activity, api_key_client, workspace, project, default_state
    ):
        url = get_create_url(workspace.slug, project.id)
        response = api_key_client.post(
            url, {"name": "Fix login bug"}, format="json"
        )

        assert response.status_code == status.HTTP_201_CREATED
        data = response.json()
        assert data["operation"] == "create_work_item"
        assert data["status"] == "success"
        assert data["state_after"]["name"] == "Fix login bug"
        assert data["errors"] == []
        assert len(data["changes"]) == 1
        assert data["changes"][0]["field"] == "created"

        assert Issue.objects.filter(
            project=project, name="Fix login bug"
        ).exists()
        mock_activity.assert_called_once()
        mock_model.assert_called_once()

    @pytest.mark.django_db
    @patch("plane.api.awi.operations.work_items.issue_activity.delay")
    @patch("plane.api.awi.operations.work_items.model_activity.delay")
    def test_create_with_state_and_priority(
        self, mock_model, mock_activity, api_key_client, workspace, project, started_state
    ):
        url = get_create_url(workspace.slug, project.id)
        response = api_key_client.post(
            url,
            {
                "name": "Urgent fix",
                "state_id": str(started_state.id),
                "priority": "urgent",
            },
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        data = response.json()
        assert data["state_after"]["priority"] == "urgent"
        assert data["state_after"]["state_id"] == str(started_state.id)

    @pytest.mark.django_db
    @patch("plane.api.awi.operations.work_items.issue_activity.delay")
    @patch("plane.api.awi.operations.work_items.model_activity.delay")
    def test_create_with_assignees_and_labels(
        self, mock_model, mock_activity, api_key_client, workspace, project, default_state, label, create_user
    ):
        url = get_create_url(workspace.slug, project.id)
        response = api_key_client.post(
            url,
            {
                "name": "Labeled and assigned",
                "assignee_ids": [str(create_user.id)],
                "label_ids": [str(label.id)],
            },
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        data = response.json()
        assert len(data["state_after"]["assignee_ids"]) >= 1
        assert len(data["state_after"]["label_ids"]) >= 1

    @pytest.mark.django_db
    @patch("plane.api.awi.operations.work_items.issue_activity.delay")
    @patch("plane.api.awi.operations.work_items.model_activity.delay")
    def test_create_with_cycle_assignment(
        self, mock_model, mock_activity, api_key_client, workspace, project, default_state, cycle
    ):
        url = get_create_url(workspace.slug, project.id)
        response = api_key_client.post(
            url,
            {
                "name": "Sprint item",
                "cycle_id": str(cycle.id),
            },
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        data = response.json()
        assert data["state_after"]["cycle_id"] == str(cycle.id)
        assert CycleIssue.objects.filter(cycle=cycle).exists()

    @pytest.mark.django_db
    @patch("plane.api.awi.operations.work_items.issue_activity.delay")
    @patch("plane.api.awi.operations.work_items.model_activity.delay")
    def test_create_with_module_assignment(
        self, mock_model, mock_activity, api_key_client, workspace, project, default_state, module
    ):
        url = get_create_url(workspace.slug, project.id)
        response = api_key_client.post(
            url,
            {
                "name": "Module item",
                "module_ids": [str(module.id)],
            },
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        data = response.json()
        assert str(module.id) in data["state_after"]["module_ids"]
        assert ModuleIssue.objects.filter(module=module).exists()

    @pytest.mark.django_db
    def test_create_invalid_state_returns_valid_values(
        self, api_key_client, workspace, project, default_state
    ):
        url = get_create_url(workspace.slug, project.id)
        response = api_key_client.post(
            url,
            {
                "name": "Bad state",
                "state_id": "00000000-0000-0000-0000-000000000000",
            },
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        data = response.json()
        assert data["status"] == "error"
        assert len(data["errors"]) == 1
        error = data["errors"][0]
        assert error["field"] == "state_id"
        assert error["code"] == "INVALID_VALUE"
        assert "valid_values" in error
        assert len(error["valid_values"]) >= 1

    def test_create_missing_name(self, api_key_client, workspace, project):
        url = get_create_url(workspace.slug, project.id)
        response = api_key_client.post(url, {}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        data = response.json()
        assert data["status"] == "error"
        assert any(e["field"] == "name" for e in data["errors"])

    @pytest.mark.django_db
    def test_create_has_next_actions(
        self, api_key_client, workspace, project, default_state
    ):
        with patch("plane.api.awi.operations.work_items.issue_activity.delay"), \
             patch("plane.api.awi.operations.work_items.model_activity.delay"):
            url = get_create_url(workspace.slug, project.id)
            response = api_key_client.post(
                url, {"name": "Test next actions"}, format="json"
            )

        data = response.json()
        assert len(data["next_actions"]) >= 1
        ops = [a["operation"] for a in data["next_actions"]]
        assert "add_to_cycle" in ops

    @pytest.mark.django_db
    def test_envelope_metadata_present(
        self, api_key_client, workspace, project, default_state
    ):
        with patch("plane.api.awi.operations.work_items.issue_activity.delay"), \
             patch("plane.api.awi.operations.work_items.model_activity.delay"):
            url = get_create_url(workspace.slug, project.id)
            response = api_key_client.post(
                url, {"name": "Metadata test"}, format="json"
            )

        data = response.json()
        assert "metadata" in data
        assert data["metadata"]["operation_id"].startswith("op_")
        assert "timestamp" in data["metadata"]

    @pytest.mark.django_db
    def test_create_invalid_cycle_returns_valid_values(
        self, api_key_client, workspace, project, default_state, cycle
    ):
        url = get_create_url(workspace.slug, project.id)
        response = api_key_client.post(
            url,
            {
                "name": "Bad cycle item",
                "cycle_id": "00000000-0000-0000-0000-000000000000",
            },
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        data = response.json()
        assert data["status"] == "error"
        error = data["errors"][0]
        assert error["field"] == "cycle_id"
        assert error["code"] == "INVALID_VALUE"
        assert "valid_values" in error
        assert len(error["valid_values"]) >= 1
        assert any(c["name"] == "Sprint 1" for c in error["valid_values"])

    @pytest.mark.django_db
    def test_create_invalid_module_returns_valid_values(
        self, api_key_client, workspace, project, default_state, module
    ):
        url = get_create_url(workspace.slug, project.id)
        response = api_key_client.post(
            url,
            {
                "name": "Bad module item",
                "module_ids": ["00000000-0000-0000-0000-000000000000"],
            },
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        data = response.json()
        assert data["status"] == "error"
        error = data["errors"][0]
        assert error["field"] == "module_ids"
        assert error["code"] == "INVALID_VALUE"
        assert "valid_values" in error
        assert len(error["valid_values"]) >= 1

    @pytest.mark.django_db
    @patch("plane.api.awi.operations.work_items.issue_activity.delay")
    @patch("plane.api.awi.operations.work_items.model_activity.delay")
    def test_create_xss_script_stripped(
        self, mock_model, mock_activity,
        api_key_client, workspace, project, default_state
    ):
        url = get_create_url(workspace.slug, project.id)
        response = api_key_client.post(
            url,
            {
                "name": "XSS attempt",
                "description_html": "<p>safe</p><script>alert('xss')</script>",
            },
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        issue = Issue.objects.get(pk=response.json()["state_after"]["id"])
        assert "<script>" not in (issue.description_html or "")


@pytest.mark.contract
class TestBulkUpdateWorkItemsOperation:

    @pytest.fixture
    def issues(self, db, project, default_state, create_user):
        items = []
        for i in range(3):
            items.append(
                Issue.objects.create(
                    name=f"Bulk item {i}",
                    project=project,
                    workspace=project.workspace,
                    state=default_state,
                    created_by=create_user,
                    updated_by=create_user,
                )
            )
        return items

    @pytest.mark.django_db
    @patch("plane.api.awi.operations.work_items.issue_activity.delay")
    def test_bulk_update_priority(
        self, mock_activity, api_key_client, workspace, project, issues
    ):
        url = get_bulk_update_url(workspace.slug, project.id)
        response = api_key_client.post(
            url,
            {
                "work_item_ids": [str(i.id) for i in issues],
                "updates": {"priority": "high"},
            },
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "success"
        assert len(data["changes"]) == 1
        assert data["changes"][0]["field"] == "priority"
        assert data["changes"][0]["affected_count"] == 3

        for issue in Issue.objects.filter(id__in=[i.id for i in issues]):
            assert issue.priority == "high"

    @pytest.mark.django_db
    @patch("plane.api.awi.operations.work_items.issue_activity.delay")
    def test_bulk_update_state(
        self, mock_activity, api_key_client, workspace, project, issues, started_state
    ):
        url = get_bulk_update_url(workspace.slug, project.id)
        response = api_key_client.post(
            url,
            {
                "work_item_ids": [str(i.id) for i in issues],
                "updates": {"state_id": str(started_state.id)},
            },
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        for issue in Issue.objects.filter(id__in=[i.id for i in issues]):
            assert issue.state_id == started_state.id

    @pytest.mark.django_db
    def test_bulk_update_invalid_state_returns_valid_values(
        self, api_key_client, workspace, project, issues, default_state
    ):
        url = get_bulk_update_url(workspace.slug, project.id)
        response = api_key_client.post(
            url,
            {
                "work_item_ids": [str(issues[0].id)],
                "updates": {"state_id": "00000000-0000-0000-0000-000000000000"},
            },
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        data = response.json()
        error = data["errors"][0]
        assert error["code"] == "INVALID_VALUE"
        assert "valid_values" in error

    @pytest.mark.django_db
    def test_bulk_update_missing_work_items(
        self, api_key_client, workspace, project, default_state
    ):
        url = get_bulk_update_url(workspace.slug, project.id)
        response = api_key_client.post(
            url,
            {
                "work_item_ids": ["00000000-0000-0000-0000-000000000000"],
                "updates": {"priority": "high"},
            },
            format="json",
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND
        data = response.json()
        assert data["errors"][0]["code"] == "NOT_FOUND"

    def test_bulk_update_invalid_field(
        self, api_key_client, workspace, project
    ):
        url = get_bulk_update_url(workspace.slug, project.id)
        response = api_key_client.post(
            url,
            {
                "work_item_ids": ["00000000-0000-0000-0000-000000000001"],
                "updates": {"name": "hacked"},
            },
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_bulk_update_empty_updates(
        self, api_key_client, workspace, project
    ):
        url = get_bulk_update_url(workspace.slug, project.id)
        response = api_key_client.post(
            url,
            {
                "work_item_ids": ["00000000-0000-0000-0000-000000000001"],
                "updates": {},
            },
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    @patch("plane.api.awi.operations.work_items.issue_activity.delay")
    def test_bulk_update_has_state_before_and_after(
        self, mock_activity, api_key_client, workspace, project, issues
    ):
        url = get_bulk_update_url(workspace.slug, project.id)
        response = api_key_client.post(
            url,
            {
                "work_item_ids": [str(issues[0].id)],
                "updates": {"priority": "medium"},
            },
            format="json",
        )

        data = response.json()
        assert data["state_before"] is not None
        assert data["state_after"] is not None
        assert len(data["state_before"]) == 1
        assert len(data["state_after"]) == 1
