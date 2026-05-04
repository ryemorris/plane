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

Each test path extracts all IDs from API responses — no fixture objects
are used to shortcut discovery. This mirrors actual agent behavior.

Run with -s to see the summary table:
    python -m pytest plane/tests/benchmark/test_awi_vs_rest.py -v -s
"""

import json
import time
from dataclasses import dataclass
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone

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

    def __init__(self, api_client):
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

    def result(self, workflow, api_surface, error_recovery_calls=0):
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
# Fixtures — set up data, but tests must NOT use these objects directly
# for IDs. Tests must discover IDs through API responses.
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
        project=project, member=create_user, role=20, is_active=True,
    )
    return project


@pytest.fixture
def states(db, project, create_user):
    State.objects.create(
        name="Backlog", group=StateGroup.BACKLOG, project=project,
        workspace=project.workspace, color="#60646C", default=True,
        created_by=create_user, updated_by=create_user,
    )
    State.objects.create(
        name="In Progress", group=StateGroup.STARTED, project=project,
        workspace=project.workspace, color="#F59E0B",
        created_by=create_user, updated_by=create_user,
    )
    State.objects.create(
        name="Done", group=StateGroup.COMPLETED, project=project,
        workspace=project.workspace, color="#46A758",
        created_by=create_user, updated_by=create_user,
    )


@pytest.fixture
def label(db, project, create_user):
    Label.objects.create(
        name="bug", color="#FF0000", project=project,
        workspace=project.workspace, created_by=create_user, updated_by=create_user,
    )


@pytest.fixture
def cycle(db, project, create_user):
    Cycle.objects.create(
        name="Sprint 1", project=project, workspace=project.workspace,
        owned_by=create_user,
        start_date=timezone.now() - timedelta(days=3),
        end_date=timezone.now() + timedelta(days=11),
    )


@pytest.fixture
def module(db, project, create_user):
    Module.objects.create(
        name="Auth Module", project=project, workspace=project.workspace,
        created_by=create_user, updated_by=create_user,
    )


@pytest.fixture
def seeded_project(db, project, states, label, cycle, module):
    """Ensures all seed data exists. Tests use project's slug/id only."""
    return project


@pytest.fixture
def bulk_issues(db, seeded_project, create_user):
    backlog = State.objects.get(
        project=seeded_project, group=StateGroup.BACKLOG
    )
    items = []
    for i in range(10):
        items.append(Issue.objects.create(
            name=f"Triage item {i}",
            project=seeded_project, workspace=seeded_project.workspace,
            state=backlog,
            created_by=create_user, updated_by=create_user,
        ))
    return items


@pytest.fixture
def cycle_with_mixed_issues(db, seeded_project, create_user):
    cycle_obj = Cycle.objects.get(project=seeded_project)
    backlog = State.objects.get(project=seeded_project, group=StateGroup.BACKLOG)
    started = State.objects.get(project=seeded_project, group=StateGroup.STARTED)
    completed = State.objects.get(project=seeded_project, group=StateGroup.COMPLETED)

    distribution = [
        (backlog, 3), (started, 2), (completed, 4), (backlog, 1),
    ]
    for st, count in distribution:
        for i in range(count):
            issue = Issue.objects.create(
                name=f"{st.group} issue {i}",
                project=seeded_project, workspace=seeded_project.workspace,
                state=st, created_by=create_user, updated_by=create_user,
            )
            CycleIssue.objects.create(
                cycle=cycle_obj, issue=issue,
                project=seeded_project, workspace=seeded_project.workspace,
            )
    return seeded_project


# ---------------------------------------------------------------------------
# Helpers — extract IDs from API responses like an agent would
# ---------------------------------------------------------------------------

def find_state_by_group(states_response, group):
    """Find a state ID from a paginated states list response."""
    results = states_response
    if isinstance(results, dict) and "results" in results:
        results = results["results"]
    for s in results:
        if s.get("group") == group:
            return str(s["id"])
    raise ValueError(f"No state with group '{group}' in response")


def find_first_id(response_data, key="id"):
    """Extract the first ID from a list or paginated response."""
    results = response_data
    if isinstance(results, dict) and "results" in results:
        results = results["results"]
    if isinstance(results, list) and len(results) > 0:
        return str(results[0][key])
    raise ValueError(f"No items in response to extract '{key}' from")


def find_member_id(members_response):
    """Extract first member ID from members response."""
    results = members_response
    if isinstance(results, dict) and "results" in results:
        results = results["results"]
    if isinstance(results, list) and len(results) > 0:
        member = results[0]
        return str(member.get("member", {}).get("id", member.get("id")))
    raise ValueError("No members in response")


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
        api_key_client, workspace, seeded_project
    ):
        client = InstrumentedClient(api_key_client)
        slug = workspace.slug
        pid = str(seeded_project.id)
        base = f"/api/v1/workspaces/{slug}/projects/{pid}"

        t0 = time.perf_counter()

        # 1. Discover states — parse response to find "started" group
        r_states = client.get(f"{base}/states/")
        assert r_states.status_code == 200
        state_id = find_state_by_group(r_states.json(), "started")

        # 2. Discover labels — parse response to find first label
        r_labels = client.get(f"{base}/labels/")
        assert r_labels.status_code == 200
        label_id = find_first_id(r_labels.json())

        # 3. Discover members — parse response to find first assignable member
        r_members = client.get(f"{base}/members/")
        assert r_members.status_code == 200
        member_id = find_member_id(r_members.json())

        # 4. Create issue using discovered values
        r_create = client.post(f"{base}/work-items/", {
            "name": "REST benchmark item",
            "state": state_id,
            "priority": "high",
            "assignees": [member_id],
            "labels": [label_id],
        })
        assert r_create.status_code == 201
        issue_id = r_create.json()["id"]

        # 5. Need to discover cycles to find the ID
        r_cycles = client.get(f"{base}/cycles/")
        assert r_cycles.status_code == 200
        cycle_id = find_first_id(r_cycles.json())

        # 6. Assign to cycle using discovered cycle_id
        r_cycle_assign = client.post(
            f"{base}/cycles/{cycle_id}/cycle-issues/",
            {"issues": [issue_id]},
        )
        assert r_cycle_assign.status_code in (200, 201)

        # 7. Need to discover modules to find the ID
        r_modules = client.get(f"{base}/modules/")
        assert r_modules.status_code == 200
        module_id = find_first_id(r_modules.json())

        # 8. Assign to module using discovered module_id
        r_mod_assign = client.post(
            f"{base}/modules/{module_id}/module-issues/",
            {"issues": [issue_id]},
        )
        assert r_mod_assign.status_code in (200, 201)

        elapsed = (time.perf_counter() - t0) * 1000
        result = client.result(self.WORKFLOW, "rest")
        result.wall_clock_ms = round(elapsed, 2)

        assert result.call_count == 8
        self.__class__._rest_result = result

    @pytest.mark.django_db
    @patch("plane.api.awi.operations.work_items.issue_activity.delay")
    @patch("plane.api.awi.operations.work_items.model_activity.delay")
    def test_awi_path(
        self, mock_model, mock_activity,
        api_key_client, workspace, seeded_project
    ):
        client = InstrumentedClient(api_key_client)
        slug = workspace.slug
        pid = str(seeded_project.id)

        t0 = time.perf_counter()

        # 1. Discover ALL valid values in one call
        r_discover = client.get(
            f"/api/v1/awi/discover/create_work_item/"
            f"?slug={slug}&project_id={pid}"
        )
        assert r_discover.status_code == 200
        resolved = r_discover.json()["resolved_params"]

        # Extract IDs from discovery response
        state_id = None
        for s in resolved["state_id"]["valid_values"]:
            if s["group"] == "started":
                state_id = str(s["id"])
                break
        assert state_id is not None

        label_id = str(resolved["label_ids"]["valid_values"][0]["id"])
        member_id = resolved["assignee_ids"]["valid_values"][0]["id"]
        cycle_id = str(resolved["cycle_id"]["valid_values"][0]["id"])
        module_id = str(resolved["module_ids"]["valid_values"][0]["id"])

        # 2. Create + assign cycle + assign module in one call
        r_create = client.post(
            f"/api/v1/workspaces/{slug}/projects/{pid}/awi/work-items/create",
            {
                "name": "AWI benchmark item",
                "state_id": state_id,
                "priority": "high",
                "assignee_ids": [member_id],
                "label_ids": [label_id],
                "cycle_id": cycle_id,
                "module_ids": [module_id],
            },
        )
        assert r_create.status_code == 201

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
#
# An agent doesn't know IDs upfront. REST path must discover the target
# state, then list issues, then patch each one. AWI path discovers via
# the discover endpoint, then bulk-updates.
# ---------------------------------------------------------------------------

@pytest.mark.benchmark
class TestWorkflow2BulkTriage:

    WORKFLOW = "Bulk triage (10 items)"

    @pytest.mark.django_db
    @patch("plane.bgtasks.issue_activities_task.issue_activity.delay")
    @patch("plane.bgtasks.webhook_task.model_activity.delay")
    def test_rest_path(
        self, mock_model, mock_activity,
        api_key_client, workspace, seeded_project, bulk_issues
    ):
        client = InstrumentedClient(api_key_client)
        slug = workspace.slug
        pid = str(seeded_project.id)
        base = f"/api/v1/workspaces/{slug}/projects/{pid}"

        t0 = time.perf_counter()

        # 1. Discover target state from API
        r_states = client.get(f"{base}/states/")
        assert r_states.status_code == 200
        started_id = find_state_by_group(r_states.json(), "started")

        # 2. List work items to find IDs to update
        r_list = client.get(f"{base}/work-items/")
        assert r_list.status_code == 200
        items = r_list.json()
        if isinstance(items, dict) and "results" in items:
            items = items["results"]
        issue_ids = [str(i["id"]) for i in items[:10]]
        assert len(issue_ids) == 10

        # 3-12. Patch each issue individually
        for issue_id in issue_ids:
            r = client.patch(f"{base}/work-items/{issue_id}/", {
                "state": started_id,
                "priority": "high",
            })
            assert r.status_code == 200

        elapsed = (time.perf_counter() - t0) * 1000
        result = client.result(self.WORKFLOW, "rest")
        result.wall_clock_ms = round(elapsed, 2)

        assert result.call_count == 12
        self.__class__._rest_result = result

    @pytest.mark.django_db
    @patch("plane.api.awi.operations.work_items.issue_activity.delay")
    def test_awi_path(
        self, mock_activity,
        api_key_client, workspace, seeded_project, bulk_issues
    ):
        client = InstrumentedClient(api_key_client)
        slug = workspace.slug
        pid = str(seeded_project.id)

        t0 = time.perf_counter()

        # 1. Discover target state + valid values
        r_discover = client.get(
            f"/api/v1/awi/discover/create_work_item/"
            f"?slug={slug}&project_id={pid}"
        )
        assert r_discover.status_code == 200
        resolved = r_discover.json()["resolved_params"]
        started_id = None
        for s in resolved["state_id"]["valid_values"]:
            if s["group"] == "started":
                started_id = str(s["id"])
                break
        assert started_id is not None

        # 2. List work items to find IDs
        r_list = client.get(
            f"/api/v1/workspaces/{slug}/projects/{pid}/work-items/"
        )
        assert r_list.status_code == 200
        items = r_list.json()
        if isinstance(items, dict) and "results" in items:
            items = items["results"]
        issue_ids = [str(i["id"]) for i in items[:10]]

        # 3. Bulk update all 10 in one call
        r_update = client.post(
            f"/api/v1/workspaces/{slug}/projects/{pid}/awi/work-items/bulk-update",
            {
                "work_item_ids": issue_ids,
                "updates": {
                    "state_id": started_id,
                    "priority": "high",
                },
            },
        )
        assert r_update.status_code == 200

        elapsed = (time.perf_counter() - t0) * 1000
        result = client.result(self.WORKFLOW, "awi")
        result.wall_clock_ms = round(elapsed, 2)

        assert result.call_count == 3
        self.__class__._awi_result = result

    @pytest.mark.django_db
    def test_comparison(self):
        rest = self.__class__._rest_result
        awi = self.__class__._awi_result
        comp = BenchmarkComparison(workflow=self.WORKFLOW, rest=rest, awi=awi)
        _comparisons.append(comp)

        assert comp.call_count_reduction <= -70, (
            f"Call reduction {comp.call_count_reduction}% did not meet -70% threshold"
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
        self, api_key_client, workspace, cycle_with_mixed_issues
    ):
        client = InstrumentedClient(api_key_client)
        slug = workspace.slug
        pid = str(cycle_with_mixed_issues.id)
        base = f"/api/v1/workspaces/{slug}/projects/{pid}"

        t0 = time.perf_counter()

        # 1. List cycles to find the active one
        r_cycles = client.get(f"{base}/cycles/")
        assert r_cycles.status_code == 200
        cycle_id = find_first_id(r_cycles.json())

        # 2. Get cycle details (includes annotated counts)
        r_detail = client.get(f"{base}/cycles/{cycle_id}/")
        assert r_detail.status_code == 200

        # 3. Get cycle issues for per-item detail
        r_issues = client.get(f"{base}/cycles/{cycle_id}/cycle-issues/")
        assert r_issues.status_code == 200

        elapsed = (time.perf_counter() - t0) * 1000
        result = client.result(self.WORKFLOW, "rest")
        result.wall_clock_ms = round(elapsed, 2)

        assert result.call_count == 3
        self.__class__._rest_result = result

    @pytest.mark.django_db
    def test_awi_path(
        self, api_key_client, workspace, cycle_with_mixed_issues
    ):
        client = InstrumentedClient(api_key_client)
        slug = workspace.slug
        pid = str(cycle_with_mixed_issues.id)

        t0 = time.perf_counter()

        # 1. List cycles to find the active one (same discovery cost)
        r_cycles = client.get(
            f"/api/v1/workspaces/{slug}/projects/{pid}/cycles/"
        )
        assert r_cycles.status_code == 200
        cycle_id = find_first_id(r_cycles.json())

        # 2. Get consolidated status in one call
        r_status = client.get(
            f"/api/v1/workspaces/{slug}/projects/{pid}/awi/cycles/{cycle_id}/status"
        )
        assert r_status.status_code == 200

        data = r_status.json()
        assert data["state_after"]["issue_counts"]["total"] == 10
        assert data["state_after"]["completion_percentage"] == 40.0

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

        assert comp.call_count_reduction <= -30, (
            f"Call reduction {comp.call_count_reduction}% did not meet -30% threshold"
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
        api_key_client, workspace, seeded_project
    ):
        client = InstrumentedClient(api_key_client)
        slug = workspace.slug
        pid = str(seeded_project.id)
        base = f"/api/v1/workspaces/{slug}/projects/{pid}"

        t0 = time.perf_counter()

        # 1. Try with invalid state — gets generic error
        r1 = client.post(f"{base}/work-items/", {
            "name": "Bad state item",
            "state": "00000000-0000-0000-0000-000000000000",
        })
        assert r1.status_code == 400

        # 2. Error gives no valid_values — agent must discover states
        r2 = client.get(f"{base}/states/")
        assert r2.status_code == 200
        valid_state_id = find_state_by_group(r2.json(), "backlog")

        # 3. Retry with state extracted from discovery response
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

    @pytest.mark.django_db
    @patch("plane.api.awi.operations.work_items.issue_activity.delay")
    @patch("plane.api.awi.operations.work_items.model_activity.delay")
    def test_awi_path(
        self, mock_model, mock_activity,
        api_key_client, workspace, seeded_project
    ):
        client = InstrumentedClient(api_key_client)
        slug = workspace.slug
        pid = str(seeded_project.id)
        awi_url = f"/api/v1/workspaces/{slug}/projects/{pid}/awi/work-items/create"

        t0 = time.perf_counter()

        # 1. Try with invalid state — error includes valid_values inline
        r1 = client.post(awi_url, {
            "name": "Bad state item",
            "state_id": "00000000-0000-0000-0000-000000000000",
        })
        assert r1.status_code == 400
        error_data = r1.json()
        valid_values = error_data["errors"][0].get("valid_values", [])
        assert len(valid_values) > 0

        # Extract the first valid state from the error response itself
        valid_state_id = str(valid_values[0]["id"])

        # 2. Retry with state from error response — no extra discovery call
        r2 = client.post(awi_url, {
            "name": "Recovered item",
            "state_id": valid_state_id,
        })
        assert r2.status_code == 201

        elapsed = (time.perf_counter() - t0) * 1000
        result = client.result(self.WORKFLOW, "awi", error_recovery_calls=0)
        result.wall_clock_ms = round(elapsed, 2)

        assert result.call_count == 2
        self.__class__._awi_result = result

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
