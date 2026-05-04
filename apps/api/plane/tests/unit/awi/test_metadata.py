# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import pytest

from plane.api.awi.metadata import (
    AWI_VERSION,
    OPERATIONS,
    PRIORITY_VALUES,
    STATE_GROUPS,
    get_all_operations,
    get_operation_metadata,
)


class TestMetadataRegistry:

    def test_version_format(self):
        parts = AWI_VERSION.split(".")
        assert len(parts) == 3
        assert all(p.isdigit() for p in parts)

    def test_priority_values_complete(self):
        assert "urgent" in PRIORITY_VALUES
        assert "high" in PRIORITY_VALUES
        assert "medium" in PRIORITY_VALUES
        assert "low" in PRIORITY_VALUES
        assert "none" in PRIORITY_VALUES

    def test_state_groups_match_model(self):
        from plane.db.models.state import StateGroup

        model_groups = [choice[0] for choice in StateGroup.choices]
        for group in STATE_GROUPS:
            assert group in model_groups

    def test_get_all_operations_returns_dict(self):
        ops = get_all_operations()
        assert isinstance(ops, dict)
        assert len(ops) > 0

    def test_get_operation_metadata_exists(self):
        meta = get_operation_metadata("create_work_item")
        assert meta is not None
        assert "state" in meta
        assert "toolset" in meta
        assert "metadata" in meta

    def test_get_operation_metadata_not_found(self):
        meta = get_operation_metadata("nonexistent")
        assert meta is None

    def test_all_operations_have_required_keys(self):
        for name, op in OPERATIONS.items():
            assert "state" in op, f"{name} missing 'state'"
            assert "toolset" in op, f"{name} missing 'toolset'"
            assert "metadata" in op, f"{name} missing 'metadata'"
            assert "reads" in op["state"], f"{name} missing 'state.reads'"
            assert "writes" in op["state"], f"{name} missing 'state.writes'"
            assert "method" in op["toolset"], f"{name} missing 'toolset.method'"
            assert "description" in op["metadata"], f"{name} missing 'metadata.description'"

    def test_create_work_item_params(self):
        meta = get_operation_metadata("create_work_item")
        params = meta["toolset"]["params"]
        assert params["name"]["required"] is True
        assert params["priority"]["default"] == "none"
        assert params["priority"]["values"] == PRIORITY_VALUES

    def test_bulk_update_params(self):
        meta = get_operation_metadata("bulk_update_work_items")
        params = meta["toolset"]["params"]
        assert params["work_item_ids"]["required"] is True
        assert params["updates"]["required"] is True

    def test_bulk_update_fields_match_serializer(self):
        meta = get_operation_metadata("bulk_update_work_items")
        update_fields = set(meta["toolset"]["params"]["updates"]["fields"].keys())
        assert "assignee_ids" not in update_fields
        assert "label_ids" not in update_fields
        assert "state_id" in update_fields
        assert "priority" in update_fields

    def test_sprint_status_is_read_only(self):
        meta = get_operation_metadata("sprint_status")
        assert meta["toolset"]["method"] == "GET"
        assert meta["state"]["writes"] == []
