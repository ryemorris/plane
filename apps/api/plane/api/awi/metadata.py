# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

AWI_VERSION = "0.1.0"

PRIORITY_VALUES = ["urgent", "high", "medium", "low", "none"]

STATE_GROUPS = [
    "backlog",
    "unstarted",
    "started",
    "completed",
    "cancelled",
    "triage",
]

OPERATIONS = {
    "create_work_item": {
        "state": {
            "reads": [
                "projects",
                "states",
                "labels",
                "members",
                "cycles",
                "modules",
            ],
            "writes": [
                "issues",
                "issue_assignees",
                "issue_labels",
                "cycle_issues",
                "module_issues",
            ],
        },
        "toolset": {
            "path": "workspaces/{slug}/projects/{project_id}/awi/work-items/create",
            "method": "POST",
            "params": {
                "name": {
                    "type": "string",
                    "required": True,
                    "max_length": 255,
                },
                "description_html": {
                    "type": "string",
                    "required": False,
                },
                "state_id": {
                    "type": "uuid",
                    "required": False,
                    "note": "Defaults to project default state. Use discover endpoint for valid values.",
                },
                "priority": {
                    "type": "enum",
                    "values": PRIORITY_VALUES,
                    "default": "none",
                    "required": False,
                },
                "assignee_ids": {
                    "type": "array<uuid>",
                    "required": False,
                    "note": "Must be active project members with MEMBER role or above.",
                },
                "label_ids": {
                    "type": "array<uuid>",
                    "required": False,
                },
                "cycle_id": {
                    "type": "uuid",
                    "required": False,
                    "note": "Auto-assigns to cycle if provided.",
                },
                "module_ids": {
                    "type": "array<uuid>",
                    "required": False,
                },
                "parent_id": {
                    "type": "uuid",
                    "required": False,
                },
                "start_date": {
                    "type": "date",
                    "format": "YYYY-MM-DD",
                    "required": False,
                },
                "target_date": {
                    "type": "date",
                    "format": "YYYY-MM-DD",
                    "required": False,
                    "constraint": "Must be >= start_date.",
                },
            },
        },
        "metadata": {
            "description": "Create a work item with optional auto-assignment to cycle and modules. Combines 1-3 REST API calls into one.",
            "permissions_required": "ProjectEntityPermission (ADMIN or MEMBER role)",
            "idempotency": "Not idempotent. Use external_id + external_source for upsert behavior via the REST API.",
            "rate_limit_cost": 1,
        },
    },
    "bulk_update_work_items": {
        "state": {
            "reads": ["issues", "states", "labels", "members"],
            "writes": [
                "issues",
                "issue_assignees",
                "issue_labels",
            ],
        },
        "toolset": {
            "path": "workspaces/{slug}/projects/{project_id}/awi/work-items/bulk-update",
            "method": "POST",
            "params": {
                "work_item_ids": {
                    "type": "array<uuid>",
                    "required": True,
                    "min_length": 1,
                    "max_length": 50,
                    "note": "IDs of work items to update.",
                },
                "updates": {
                    "type": "object",
                    "required": True,
                    "note": "Fields to update on all specified work items.",
                    "fields": {
                        "state_id": {"type": "uuid"},
                        "priority": {
                            "type": "enum",
                            "values": PRIORITY_VALUES,
                        },
                        "assignee_ids": {"type": "array<uuid>"},
                        "label_ids": {"type": "array<uuid>"},
                        "start_date": {
                            "type": "date",
                            "format": "YYYY-MM-DD",
                        },
                        "target_date": {
                            "type": "date",
                            "format": "YYYY-MM-DD",
                        },
                    },
                },
            },
        },
        "metadata": {
            "description": "Apply the same update to multiple work items in a single operation. Replaces N separate PATCH calls.",
            "permissions_required": "ProjectEntityPermission (ADMIN or MEMBER role)",
            "idempotency": "Idempotent for the same inputs.",
            "rate_limit_cost": 1,
        },
    },
    "sprint_status": {
        "state": {
            "reads": ["cycles", "cycle_issues", "issues", "states"],
            "writes": [],
        },
        "toolset": {
            "path": "workspaces/{slug}/projects/{project_id}/awi/cycles/{cycle_id}/status",
            "method": "GET",
            "params": {},
        },
        "metadata": {
            "description": "Get consolidated sprint health: issue counts by state group, days remaining, and completion percentage. Replaces 3+ REST API calls.",
            "permissions_required": "ProjectEntityPermission (any project member)",
            "idempotency": "Read-only, always safe.",
            "rate_limit_cost": 1,
        },
    },
}


def get_operation_metadata(operation_name):
    return OPERATIONS.get(operation_name)


def get_all_operations():
    return OPERATIONS
