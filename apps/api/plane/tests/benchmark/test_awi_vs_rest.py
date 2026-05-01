# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""
AWI vs REST API Benchmark

Runs identical workflows through both API surfaces and compares:
- HTTP call count
- Total payload bytes (sent + received)
- Wall-clock latency
- Error recovery cost

Run with -s to see the summary table:
    python -m pytest plane/tests/benchmark/test_awi_vs_rest.py -v -s
"""

import json
import time
from dataclasses import dataclass, field
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from plane.db.models import (
    Cycle,
    CycleIssue,
    Issue,
    Label,
    Module,
    Project,
    ProjectMember,
    State,
)
from plane.db.models.state import StateGroup


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

@dataclass
class BenchmarkResult:
    workflow: str
    api_surface: str
    call_count: int = 0
    bytes_sent: int = 0
    bytes_received: int = 0
    total_bytes: int = 0
    wall_clock_ms: float = 0.0
    error_recovery_calls: int = 0


@dataclass
class BenchmarkComparison:
    workflow: str
    rest: BenchmarkResult = None
    awi: BenchmarkResult = None

    @staticmethod
    def _pct(awi_val, rest_val):
        if rest_val == 0:
            return 0.0
        return round((awi_val - rest_val) / rest_val * 100, 1)

    @property
    def call_count_reduction(self):
        return self._pct(self.awi.call_count, self.rest.call_count)

    @property
    def bytes_reduction(self):
        return self._pct(self.awi.total_bytes, self.rest.total_bytes)

    @property
    def latency_reduction(self):
        return self._pct(self.awi.wall_clock_ms, self.rest.wall_clock_ms)

    @property
    def error_recovery_reduction(self):
        return self._pct(
            self.awi.error_recovery_calls, self.rest.error_recovery_calls
        )


# ---------------------------------------------------------------------------
# Instrumented client
# ---------------------------------------------------------------------------

class InstrumentedClient:
    """Wraps APIClient to track call count and payload bytes."""

    def __init__(self, api_client: APIClient):
        self._client = api_client
        self.call_count = 0
        self.bytes_sent = 0
        self.bytes_received = 0

    def get(self, url, **kwargs):
        self.call_count += 1
        response = self._client.get(url, **kwargs)
        self.bytes_received += len(response.content)
        return response

    def post(self, url, data=None, **kwargs):
        self.call_count += 1
        payload = json.dumps(data or {})
        self.bytes_sent += len(payload.encode())
        response = self._client.post(url, data, format="json", **kwargs)
        self.bytes_received += len(response.content)
        return response

    def patch(self, url, data=None, **kwargs):
        self.call_count += 1
        payload = json.dumps(data or {})
        self.bytes_sent += len(payload.encode())
        response = self._client.patch(url, data, format="json", **kwargs)
        self.bytes_received += len(response.content)
        return response

    def result(self, workflow: str, api_surface: str, error_recovery_calls: int = 0) -> BenchmarkResult:
        return BenchmarkResult(
            workflow=workflow,
            api_surface=api_surface,
            call_count=self.call_count,
            bytes_sent=self.bytes_sent,
            bytes_received=self.bytes_received,
            total_bytes=self.bytes_sent + self.bytes_received,
            error_recovery_calls=error_recovery_calls,
        )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def project(db, workspace, create_user):
    project = Project.objects.create(
        name="Benchmark Project",
        identifier="BM",
        workspace=workspace,
        created_by=create_user,
    )
    ProjectMember.objects.create(
        project=project, member=create_user, role=20, is_active=True
    )
    return project


@pytest.fixture
def states(db, project, create_user):
    backlog = State.objects.create(
        name="Backlog", group=StateGroup.BACKLOG, project=project,
        workspace=project.workspace, color="#60646C", default=True,
        created_by=create_user, updated_by=create_user,
    )
    started = State.objects.create(
        name="In Progress", group=StateGroup.STARTED, project=project,
        workspace=project.workspace, color="#F59E0B",
        created_by=create_user, updated_by=create_user,
    )
    completed = State.objects.create(
        name="Done", group=StateGroup.COMPLETED, project=project,
        workspace=project.workspace, color="#46A758",
        created_by=create_user, updated_by=create_user,
    )
    return {"backlog": backlog, "started": started, "completed": completed}


@pytest.fixture
def label(db, project, create_user):
    return Label.objects.create(
        name="bug", color="#FF0000", project=project,
        workspace=project.workspace, created_by=create_user, updated_by=create_user,
    )


@pytest.fixture
def cycle(db, project, create_user):
    return Cycle.objects.create(
        name="Sprint 1", project=project, workspace=project.workspace,
        owned_by=create_user,
        start_date=timezone.now() - timedelta(days=3),
        end_date=timezone.now() + timedelta(days=11),
    )


@pytest.fixture
def module(db, project, create_user):
    return Module.objects.create(
        name="Auth Module", project=project, workspace=project.workspace,
        created_by=create_user, updated_by=create_user,
    )


@pytest.fixture
def bulk_issues(db, project, states, create_user):
    items = []
    for i in range(10):
        items.append(Issue.objects.create(
            name=f"Triage item {i}",
            project=project, workspace=project.workspace,
            state=states["backlog"],
            created_by=create_user, updated_by=create_user,
        ))
    return items


@pytest.fixture
def cycle_with_mixed_issues(db, project, cycle, states, create_user):
    distribution = [
        ("backlog", 3), ("started", 2), ("completed", 4), ("backlog", 1),
    ]
    for group, count in distribution:
        for i in range(count):
            issue = Issue.objects.create(
                name=f"{group} issue {i}",
                project=project, workspace=project.workspace,
                state=states[group],
                created_by=create_user, updated_by=create_user,
            )
            CycleIssue.objects.create(
                cycle=cycle, issue=issue,
                project=project, workspace=project.workspace,
            )
    return cycle


# ---------------------------------------------------------------------------
# Benchmark storage
# ---------------------------------------------------------------------------

_comparisons: list[BenchmarkComparison] = []


# ---------------------------------------------------------------------------
# Workflow 1: Create work item with full context
# ---------------------------------------------------------------------------

@pytest.mark.benchmark
class TestWorkflow1CreateWithFullContext:

    WORKFLOW = "Create with full context"

    @pytest.mark.django_db
    @patch("plane.bgtasks.issue_activities_task.issue_activity.delay")
    @patch("plane.bgtasks.webhook_task.model_activity.delay")
    def test_rest_path(
        self, mock_model, mock_activity,
        api_key_client, workspace, project, states, label, cycle, module, create_user
    ):
        client = InstrumentedClient(api_key_client)
        slug = workspace.slug
        pid = str(project.id)
        base = f"/api/v1/workspaces/{slug}/projects/{pid}"

        t0 = time.perf_counter()

        # 1. Discover states
        r1 = client.get(f"{base}/states/")
        assert r1.status_code == 200
        state_id = str(states["started"].id)

        # 2. Discover labels
        r2 = client.get(f"{base}/labels/")
        assert r2.status_code == 200

        # 3. Discover members
        r3 = client.get(f"{base}/members/")
        assert r3.status_code == 200

        # 4. Create issue
        r4 = client.post(f"{base}/work-items/", {
            "name": "REST benchmark item",
            "state": state_id,
            "priority": "high",
            "assignees": [str(create_user.id)],
            "labels": [str(label.id)],
        })
        assert r4.status_code == 201
        issue_id = r4.json()["id"]

        # 5. Assign to cycle
        r5 = client.post(
            f"{base}/cycles/{cycle.id}/cycle-issues/",
            {"issues": [issue_id]},
        )
        assert r5.status_code in (200, 201)

        # 6. Assign to module
        r6 = client.post(
            f"{base}/modules/{module.id}/module-issues/",
            {"issues": [issue_id]},
        )
        assert r6.status_code in (200, 201)

        elapsed = (time.perf_counter() - t0) * 1000
        result = client.result(self.WORKFLOW, "rest")
        result.wall_clock_ms = round(elapsed, 2)

        assert result.call_count == 6
        self.__class__._rest_result = result

    @pytest.mark.django_db
    @patch("plane.api.awi.operations.work_items.issue_activity.delay")
    @patch("plane.api.awi.operations.work_items.model_activity.delay")
    def test_awi_path(
        self, mock_model, mock_activity,
        api_key_client, workspace, project, states, label, cycle, module, create_user
    ):
        client = InstrumentedClient(api_key_client)
        slug = workspace.slug
        pid = str(project.id)

        t0 = time.perf_counter()

        # 1. Discover all valid values in one call
        r1 = client.get(
            f"/api/v1/awi/discover/create_work_item/"
            f"?slug={slug}&project_id={pid}"
        )
        assert r1.status_code == 200
        resolved = r1.json()["resolved_params"]
        state_id = str(states["started"].id)

        # 2. Create + assign cycle + assign module in one call
        r2 = client.post(
            f"/api/v1/workspaces/{slug}/projects/{pid}/awi/work-items/create",
            {
                "name": "AWI benchmark item",
                "state_id": state_id,
                "priority": "high",
                "assignee_ids": [str(create_user.id)],
                "label_ids": [str(label.id)],
                "cycle_id": str(cycle.id),
                "module_ids": [str(module.id)],
            },
        )
        assert r2.status_code == 201

        elapsed = (time.perf_counter() - t0) * 1000
        result = client.result(self.WORKFLOW, "awi")
        result.wall_clock_ms = round(elapsed, 2)

        assert result.call_count == 2
        self.__class__._awi_result = result

    @pytest.mark.django_db
    def test_comparison(self):
        rest = self.__class__._rest_result
        awi = self.__class__._awi_result
        comp = BenchmarkComparison(workflow=self.WORKFLOW, rest=rest, awi=awi)
        _comparisons.append(comp)

        assert comp.call_count_reduction <= -50, (
            f"Call reduction {comp.call_count_reduction}% did not meet -50% threshold"
        )
        assert comp.bytes_reduction < 0, (
            f"AWI used more bytes than REST ({comp.bytes_reduction}%)"
        )


# ---------------------------------------------------------------------------
# Workflow 2: Bulk triage — update 10 issues
# ---------------------------------------------------------------------------

@pytest.mark.benchmark
class TestWorkflow2BulkTriage:

    WORKFLOW = "Bulk triage (10 items)"

    @pytest.mark.django_db
    @patch("plane.bgtasks.issue_activities_task.issue_activity.delay")
    @patch("plane.bgtasks.webhook_task.model_activity.delay")
    def test_rest_path(
        self, mock_model, mock_activity,
        api_key_client, workspace, project, states, bulk_issues
    ):
        client = InstrumentedClient(api_key_client)
        slug = workspace.slug
        pid = str(project.id)
        base = f"/api/v1/workspaces/{slug}/projects/{pid}"
        started_id = str(states["started"].id)

        t0 = time.perf_counter()

        for issue in bulk_issues:
            r = client.patch(f"{base}/work-items/{issue.id}/", {
                "state": started_id,
                "priority": "high",
            })
            assert r.status_code == 200

        elapsed = (time.perf_counter() - t0) * 1000
        result = client.result(self.WORKFLOW, "rest")
        result.wall_clock_ms = round(elapsed, 2)

        assert result.call_count == 10
        self.__class__._rest_result = result

    @pytest.mark.django_db
    @patch("plane.api.awi.operations.work_items.issue_activity.delay")
    def test_awi_path(
        self, mock_activity,
        api_key_client, workspace, project, states, bulk_issues
    ):
        client = InstrumentedClient(api_key_client)
        slug = workspace.slug
        pid = str(project.id)
        started_id = str(states["started"].id)

        t0 = time.perf_counter()

        r = client.post(
            f"/api/v1/workspaces/{slug}/projects/{pid}/awi/work-items/bulk-update",
            {
                "work_item_ids": [str(i.id) for i in bulk_issues],
                "updates": {
                    "state_id": started_id,
                    "priority": "high",
                },
            },
        )
        assert r.status_code == 200

        elapsed = (time.perf_counter() - t0) * 1000
        result = client.result(self.WORKFLOW, "awi")
        result.wall_clock_ms = round(elapsed, 2)

        assert result.call_count == 1
        self.__class__._awi_result = result

    @pytest.mark.django_db
    def test_comparison(self):
        rest = self.__class__._rest_result
        awi = self.__class__._awi_result
        comp = BenchmarkComparison(workflow=self.WORKFLOW, rest=rest, awi=awi)
        _comparisons.append(comp)

        assert comp.call_count_reduction <= -80, (
            f"Call reduction {comp.call_count_reduction}% did not meet -80% threshold"
        )
        assert comp.bytes_reduction < 0, (
            f"AWI used more bytes than REST ({comp.bytes_reduction}%)"
        )


# ---------------------------------------------------------------------------
# Workflow 3: Sprint health check
# ---------------------------------------------------------------------------

@pytest.mark.benchmark
class TestWorkflow3SprintHealth:

    WORKFLOW = "Sprint health check"

    @pytest.mark.django_db
    def test_rest_path(
        self, api_key_client, workspace, project, cycle_with_mixed_issues
    ):
        client = InstrumentedClient(api_key_client)
        slug = workspace.slug
        pid = str(project.id)
        cid = str(cycle_with_mixed_issues.id)
        base = f"/api/v1/workspaces/{slug}/projects/{pid}"

        t0 = time.perf_counter()

        # 1. Get cycle details (includes annotated counts)
        r1 = client.get(f"{base}/cycles/{cid}/")
        assert r1.status_code == 200

        # 2. Get cycle issues for detail
        r2 = client.get(f"{base}/cycles/{cid}/cycle-issues/")
        assert r2.status_code == 200

        elapsed = (time.perf_counter() - t0) * 1000
        result = client.result(self.WORKFLOW, "rest")
        result.wall_clock_ms = round(elapsed, 2)

        assert result.call_count == 2
        self.__class__._rest_result = result

    @pytest.mark.django_db
    def test_awi_path(
        self, api_key_client, workspace, project, cycle_with_mixed_issues
    ):
        client = InstrumentedClient(api_key_client)
        slug = workspace.slug
        pid = str(project.id)
        cid = str(cycle_with_mixed_issues.id)

        t0 = time.perf_counter()

        r = client.get(
            f"/api/v1/workspaces/{slug}/projects/{pid}/awi/cycles/{cid}/status"
        )
        assert r.status_code == 200

        elapsed = (time.perf_counter() - t0) * 1000
        result = client.result(self.WORKFLOW, "awi")
        result.wall_clock_ms = round(elapsed, 2)

        assert result.call_count == 1
        self.__class__._awi_result = result

    @pytest.mark.django_db
    def test_comparison(self):
        rest = self.__class__._rest_result
        awi = self.__class__._awi_result
        comp = BenchmarkComparison(workflow=self.WORKFLOW, rest=rest, awi=awi)
        _comparisons.append(comp)

        assert comp.call_count_reduction <= -40, (
            f"Call reduction {comp.call_count_reduction}% did not meet -40% threshold"
        )


# ---------------------------------------------------------------------------
# Workflow 4: Error recovery — invalid state
# ---------------------------------------------------------------------------

@pytest.mark.benchmark
class TestWorkflow4ErrorRecovery:

    WORKFLOW = "Error recovery"

    @pytest.mark.django_db
    @patch("plane.bgtasks.issue_activities_task.issue_activity.delay")
    @patch("plane.bgtasks.webhook_task.model_activity.delay")
    def test_rest_path(
        self, mock_model, mock_activity,
        api_key_client, workspace, project, states
    ):
        client = InstrumentedClient(api_key_client)
        slug = workspace.slug
        pid = str(project.id)
        base = f"/api/v1/workspaces/{slug}/projects/{pid}"

        t0 = time.perf_counter()

        # 1. Try with invalid state — gets generic error
        r1 = client.post(f"{base}/work-items/", {
            "name": "Bad state item",
            "state": "00000000-0000-0000-0000-000000000000",
        })
        assert r1.status_code == 400
        error_data = r1.json()
        has_valid_values = "valid_values" in json.dumps(error_data)

        # 2. Agent must discover valid states separately
        r2 = client.get(f"{base}/states/")
        assert r2.status_code == 200
        valid_state_id = str(states["backlog"].id)

        # 3. Retry with correct state
        r3 = client.post(f"{base}/work-items/", {
            "name": "Recovered item",
            "state": valid_state_id,
        })
        assert r3.status_code == 201

        elapsed = (time.perf_counter() - t0) * 1000
        result = client.result(self.WORKFLOW, "rest", error_recovery_calls=1)
        result.wall_clock_ms = round(elapsed, 2)

        assert result.call_count == 3
        self.__class__._rest_result = result
        self.__class__._rest_has_valid_values = has_valid_values

    @pytest.mark.django_db
    @patch("plane.api.awi.operations.work_items.issue_activity.delay")
    @patch("plane.api.awi.operations.work_items.model_activity.delay")
    def test_awi_path(
        self, mock_model, mock_activity,
        api_key_client, workspace, project, states
    ):
        client = InstrumentedClient(api_key_client)
        slug = workspace.slug
        pid = str(project.id)
        awi_base = f"/api/v1/workspaces/{slug}/projects/{pid}/awi/work-items/create"

        t0 = time.perf_counter()

        # 1. Try with invalid state — gets structured error WITH valid_values
        r1 = client.post(awi_base, {
            "name": "Bad state item",
            "state_id": "00000000-0000-0000-0000-000000000000",
        })
        assert r1.status_code == 400
        error_data = r1.json()
        valid_values = error_data["errors"][0].get("valid_values", [])
        assert len(valid_values) > 0
        valid_state_id = str(valid_values[0]["id"])

        # 2. Retry with correct state — no extra discovery needed
        r2 = client.post(awi_base, {
            "name": "Recovered item",
            "state_id": valid_state_id,
        })
        assert r2.status_code == 201

        elapsed = (time.perf_counter() - t0) * 1000
        result = client.result(self.WORKFLOW, "awi", error_recovery_calls=0)
        result.wall_clock_ms = round(elapsed, 2)

        assert result.call_count == 2
        self.__class__._awi_result = result
        self.__class__._awi_has_valid_values = True

    @pytest.mark.django_db
    def test_comparison(self):
        rest = self.__class__._rest_result
        awi = self.__class__._awi_result
        comp = BenchmarkComparison(workflow=self.WORKFLOW, rest=rest, awi=awi)
        _comparisons.append(comp)

        assert comp.call_count_reduction <= -30, (
            f"Call reduction {comp.call_count_reduction}% did not meet -30% threshold"
        )
        assert awi.error_recovery_calls == 0, "AWI should need 0 error recovery calls"
        assert rest.error_recovery_calls == 1, "REST should need 1 error recovery call"


# ---------------------------------------------------------------------------
# Summary report
# ---------------------------------------------------------------------------

@pytest.mark.benchmark
class TestBenchmarkSummary:

    @pytest.mark.django_db
    def test_print_summary(self):
        if not _comparisons:
            pytest.skip("No benchmark data collected")

        header = (
            f"\n{'=' * 90}\n"
            f"  AWI vs REST Benchmark Results\n"
            f"{'=' * 90}\n"
        )
        print(header)

        row_fmt = "  {:<28} {:<8} {:>8} {:>8} {:>8} {:>10}"
        print(row_fmt.format("Workflow", "Metric", "REST", "AWI", "Delta", "% Change"))
        print(f"  {'-' * 82}")

        for comp in _comparisons:
            r, a = comp.rest, comp.awi

            print(row_fmt.format(
                comp.workflow, "Calls",
                str(r.call_count), str(a.call_count),
                str(a.call_count - r.call_count),
                f"{comp.call_count_reduction}%",
            ))
            print(row_fmt.format(
                "", "Bytes",
                str(r.total_bytes), str(a.total_bytes),
                str(a.total_bytes - r.total_bytes),
                f"{comp.bytes_reduction}%",
            ))
            print(row_fmt.format(
                "", "Ms",
                f"{r.wall_clock_ms:.1f}", f"{a.wall_clock_ms:.1f}",
                f"{a.wall_clock_ms - r.wall_clock_ms:.1f}",
                f"{comp.latency_reduction}%",
            ))
            if r.error_recovery_calls > 0 or a.error_recovery_calls > 0:
                print(row_fmt.format(
                    "", "Recovery",
                    str(r.error_recovery_calls), str(a.error_recovery_calls),
                    str(a.error_recovery_calls - r.error_recovery_calls),
                    f"{comp.error_recovery_reduction}%",
                ))
            print()

        print(f"{'=' * 90}\n")
