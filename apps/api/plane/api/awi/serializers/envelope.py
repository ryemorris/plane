# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from rest_framework import serializers


class AWIErrorSerializer(serializers.Serializer):
    field = serializers.CharField()
    code = serializers.CharField()
    message = serializers.CharField()
    valid_values = serializers.ListField(
        child=serializers.DictField(), required=False
    )


class AWINextActionSerializer(serializers.Serializer):
    operation = serializers.CharField()
    description = serializers.CharField()
    endpoint = serializers.CharField(required=False)
    params = serializers.DictField(required=False)


class AWIMetadataSerializer(serializers.Serializer):
    operation_id = serializers.CharField()
    timestamp = serializers.DateTimeField()
    rate_limit_remaining = serializers.IntegerField(
        required=False, allow_null=True
    )


class AWIEnvelopeSerializer(serializers.Serializer):
    operation = serializers.CharField()
    status = serializers.ChoiceField(
        choices=["success", "partial", "error"]
    )
    state_before = serializers.DictField(
        required=False, allow_null=True
    )
    state_after = serializers.DictField(
        required=False, allow_null=True
    )
    changes = serializers.ListField(
        child=serializers.DictField(), required=False
    )
    metadata = AWIMetadataSerializer()
    next_actions = AWINextActionSerializer(many=True, required=False)
    errors = AWIErrorSerializer(many=True, required=False)
