# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from rest_framework import serializers

from plane.api.awi.metadata import PRIORITY_VALUES


class CreateWorkItemInputSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    description_html = serializers.CharField(required=False, allow_blank=True)
    state_id = serializers.UUIDField(required=False)
    priority = serializers.ChoiceField(
        choices=[(p, p) for p in PRIORITY_VALUES],
        required=False,
        default="none",
    )
    assignee_ids = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        default=list,
    )
    label_ids = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        default=list,
    )
    cycle_id = serializers.UUIDField(required=False, allow_null=True)
    module_ids = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        default=list,
    )
    parent_id = serializers.UUIDField(required=False, allow_null=True)
    start_date = serializers.DateField(required=False, allow_null=True)
    target_date = serializers.DateField(required=False, allow_null=True)

    def validate_description_html(self, value):
        if not value:
            return value
        from lxml import html
        from plane.utils.content_validator import validate_html_content

        try:
            parsed = html.fromstring(value)
            value = html.tostring(parsed, encoding="unicode")
        except Exception:
            raise serializers.ValidationError("Invalid HTML")

        is_valid, error_msg, sanitized = validate_html_content(value)
        if not is_valid:
            raise serializers.ValidationError("HTML content is not valid")
        return sanitized if sanitized is not None else value

    def validate(self, data):
        start = data.get("start_date")
        target = data.get("target_date")
        if start and target and start > target:
            raise serializers.ValidationError(
                "start_date cannot exceed target_date"
            )
        return data


class BulkUpdateWorkItemsInputSerializer(serializers.Serializer):
    work_item_ids = serializers.ListField(
        child=serializers.UUIDField(),
        min_length=1,
        max_length=50,
    )
    updates = serializers.DictField()

    def validate_updates(self, value):
        allowed_fields = {
            "state_id",
            "priority",
            "start_date",
            "target_date",
        }
        invalid = set(value.keys()) - allowed_fields
        if invalid:
            raise serializers.ValidationError(
                f"Cannot update fields: {', '.join(sorted(invalid))}. "
                f"Allowed: {', '.join(sorted(allowed_fields))}"
            )
        if not value:
            raise serializers.ValidationError(
                "At least one field must be specified in updates."
            )
        if "priority" in value and value["priority"] not in PRIORITY_VALUES:
            raise serializers.ValidationError(
                f"Invalid priority: {value['priority']}. "
                f"Valid values: {', '.join(PRIORITY_VALUES)}"
            )
        return value
