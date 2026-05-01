# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import pytest
from datetime import timedelta
from django.utils import timezone
from rest_framework import status

from plane.db.models import (
    Cycle,
    CycleIssue,
    Issue,
    Project,
    ProjectMember,
    State,
)
from plane.db.models.state import StateGroup


@pytest.fixture
def project(db, workspace, create_user):
    project = Project.objects.create(
        name="Sprint Test Project",
        identifier="SPT",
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
def backlog_state(db, project, create_user):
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
def completed_state(db, project, create_user):
    return State.objects.create(
        name="Done",
        group=StateGroup.COMPLETED,
        project=project,
        workspace=project.workspace,
        color="#46A758",
        created_by=create_user,
        updated_by=create_user,
    )


@pytest.fixture
def active_cycle(db, project, create_user):
    return Cycle.objects.create(
        name="Active Sprint",
        project=project,
        workspace=project.workspace,
        owned_by=create_user,
        start_date=timezone.now() - timedelta(days=3),
        end_date=timezone.now() + timedelta(days=11),
    )


@pytest.fixture
def cycle_with_issues(
    db, project, active_cycle, backlog_state, started_state, completed_state, create_user
):
    issues = []
    for i, (name, st) in enumerate([
        ("Backlog 1", backlog_state),
        ("Backlog 2", backlog_state),
        ("In Progress 1", started_state),
        ("Done 1", completed_state),
        ("Done 2", completed_state),
    ]):
        issue = Issue.objects.create(
            name=name,
            project=project,
            workspace=project.workspace,
            state=st,
            created_by=create_user,
            updated_by=create_user,
        )
        CycleIssue.objects.create(
            cycle=active_cycle,
            issue=issue,
            project=project,
            workspace=project.workspace,
        )
        issues.append(issue)
    return issues


def get_status_url(workspace_slug, project_id, cycle_id):
    return f"/api/v1/workspaces/{workspace_slug}/projects/{project_id}/awi/cycles/{cycle_id}/status"


@pytest.mark.contract
class TestSprintStatusOperation:

    @pytest.mark.django_db
    def test_sprint_status_basic(
        self, api_key_client, workspace, project, active_cycle, cycle_with_issues
    ):
        url = get_status_url(workspace.slug, project.id, active_cycle.id)
        response = api_key_client.get(url)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["operation"] == "sprint_status"
        assert data["status"] == "success"

        state = data["state_after"]
        assert state["cycle_name"] == "Active Sprint"
        assert state["issue_counts"]["total"] == 5
        assert state["issue_counts"]["completed"] == 2
        assert state["issue_counts"]["started"] == 1
        assert state["issue_counts"]["backlog"] == 2

    @pytest.mark.django_db
    def test_sprint_status_completion_percentage(
        self, api_key_client, workspace, project, active_cycle, cycle_with_issues
    ):
        url = get_status_url(workspace.slug, project.id, active_cycle.id)
        response = api_key_client.get(url)

        data = response.json()
        assert data["state_after"]["completion_percentage"] == 40.0

    @pytest.mark.django_db
    def test_sprint_status_days_remaining(
        self, api_key_client, workspace, project, active_cycle, cycle_with_issues
    ):
        url = get_status_url(workspace.slug, project.id, active_cycle.id)
        response = api_key_client.get(url)

        data = response.json()
        assert data["state_after"]["days_remaining"] is not None
        assert data["state_after"]["days_remaining"] >= 10

    @pytest.mark.django_db
    def test_sprint_status_empty_cycle(
        self, api_key_client, workspace, project, active_cycle
    ):
        url = get_status_url(workspace.slug, project.id, active_cycle.id)
        response = api_key_client.get(url)

        data = response.json()
        assert data["state_after"]["issue_counts"]["total"] == 0
        assert data["state_after"]["completion_percentage"] == 0.0

    @pytest.mark.django_db
    def test_sprint_status_not_found(
        self, api_key_client, workspace, project
    ):
        url = get_status_url(
            workspace.slug, project.id, "00000000-0000-0000-0000-000000000000"
        )
        response = api_key_client.get(url)

        assert response.status_code == status.HTTP_404_NOT_FOUND
        data = response.json()
        assert data["status"] == "error"

    @pytest.mark.django_db
    def test_sprint_status_next_actions_when_items_not_started(
        self, api_key_client, workspace, project, active_cycle, cycle_with_issues
    ):
        url = get_status_url(workspace.slug, project.id, active_cycle.id)
        response = api_key_client.get(url)

        data = response.json()
        assert len(data["next_actions"]) >= 1
        assert data["next_actions"][0]["operation"] == "bulk_update_work_items"

    @pytest.mark.django_db
    def test_sprint_status_envelope_structure(
        self, api_key_client, workspace, project, active_cycle, cycle_with_issues
    ):
        url = get_status_url(workspace.slug, project.id, active_cycle.id)
        response = api_key_client.get(url)

        data = response.json()
        assert "operation" in data
        assert "status" in data
        assert "metadata" in data
        assert "next_actions" in data
        assert "errors" in data
        assert data["metadata"]["operation_id"].startswith("op_")
