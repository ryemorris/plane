# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import pytest
from rest_framework import status

from plane.db.models import (
    Label,
    Project,
    ProjectMember,
    State,
)
from plane.db.models.state import StateGroup


@pytest.fixture
def project(db, workspace, create_user):
    project = Project.objects.create(
        name="AWI Test Project",
        identifier="AWI",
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
def project_with_states(db, project, create_user):
    State.objects.create(
        name="Backlog",
        group=StateGroup.BACKLOG,
        project=project,
        workspace=project.workspace,
        color="#60646C",
        default=True,
        created_by=create_user,
        updated_by=create_user,
    )
    State.objects.create(
        name="In Progress",
        group=StateGroup.STARTED,
        project=project,
        workspace=project.workspace,
        color="#F59E0B",
        created_by=create_user,
        updated_by=create_user,
    )
    return project


@pytest.fixture
def project_with_labels(db, project, create_user):
    Label.objects.create(
        name="bug",
        color="#FF0000",
        project=project,
        workspace=project.workspace,
        created_by=create_user,
        updated_by=create_user,
    )
    return project


@pytest.mark.contract
class TestAWIDiscoveryEndpoint:

    def test_discover_returns_all_operations(self, api_key_client):
        response = api_key_client.get("/api/v1/awi/discover/")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert "version" in data
        assert "operations" in data
        assert "create_work_item" in data["operations"]
        assert "bulk_update_work_items" in data["operations"]
        assert "sprint_status" in data["operations"]

    @pytest.mark.django_db
    def test_discover_operation_structure(self, api_key_client):
        response = api_key_client.get("/api/v1/awi/discover/")

        data = response.json()
        op = data["operations"]["create_work_item"]
        assert "state" in op
        assert "toolset" in op
        assert "metadata" in op
        assert "reads" in op["state"]
        assert "writes" in op["state"]
        assert "params" in op["toolset"]
        assert "method" in op["toolset"]

    def test_discover_unauthenticated(self, api_client):
        response = api_client.get("/api/v1/awi/discover/")
        assert response.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.contract
class TestAWIOperationMetadataEndpoint:

    def test_operation_metadata_without_context(self, api_key_client):
        response = api_key_client.get(
            "/api/v1/awi/discover/create_work_item/"
        )

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["operation"] == "create_work_item"
        assert data["resolved_params"] is None
        assert "hint" in data

    def test_unknown_operation(self, api_key_client):
        response = api_key_client.get(
            "/api/v1/awi/discover/nonexistent_operation/"
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND

    @pytest.mark.django_db
    def test_operation_metadata_with_resolved_values(
        self, api_key_client, workspace, project_with_states
    ):
        response = api_key_client.get(
            f"/api/v1/awi/discover/create_work_item/"
            f"?slug={workspace.slug}&project_id={project_with_states.id}"
        )

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["resolved_params"] is not None

        resolved = data["resolved_params"]
        assert "state_id" in resolved
        assert "assignee_ids" in resolved
        assert "label_ids" in resolved
        assert "cycle_id" in resolved
        assert "module_ids" in resolved

        states = resolved["state_id"]["valid_values"]
        assert len(states) >= 2
        state_names = [s["name"] for s in states]
        assert "Backlog" in state_names
        assert "In Progress" in state_names

    @pytest.mark.django_db
    def test_resolved_members_include_current_user(
        self, api_key_client, workspace, project
    ):
        response = api_key_client.get(
            f"/api/v1/awi/discover/create_work_item/"
            f"?slug={workspace.slug}&project_id={project.id}"
        )

        data = response.json()
        members = data["resolved_params"]["assignee_ids"]["valid_values"]
        assert len(members) >= 1

    @pytest.mark.django_db
    def test_resolved_labels(
        self, api_key_client, workspace, project_with_labels
    ):
        response = api_key_client.get(
            f"/api/v1/awi/discover/create_work_item/"
            f"?slug={workspace.slug}&project_id={project_with_labels.id}"
        )

        data = response.json()
        labels = data["resolved_params"]["label_ids"]["valid_values"]
        assert len(labels) >= 1
        assert labels[0]["name"] == "bug"

    @pytest.mark.django_db
    def test_sprint_status_resolves_no_params(
        self, api_key_client, workspace, project_with_states
    ):
        response = api_key_client.get(
            f"/api/v1/awi/discover/sprint_status/"
            f"?slug={workspace.slug}&project_id={project_with_states.id}"
        )

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        resolved = data["resolved_params"]
        assert resolved == {}

    @pytest.mark.django_db
    def test_bulk_update_resolves_only_state(
        self, api_key_client, workspace, project_with_states
    ):
        response = api_key_client.get(
            f"/api/v1/awi/discover/bulk_update_work_items/"
            f"?slug={workspace.slug}&project_id={project_with_states.id}"
        )

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        resolved = data["resolved_params"]
        assert "state_id" not in resolved
        assert "assignee_ids" not in resolved
        assert "label_ids" not in resolved
        assert "cycle_id" not in resolved
        assert "module_ids" not in resolved
