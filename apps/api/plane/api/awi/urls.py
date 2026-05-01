# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.urls import path

from .discovery import AWIDiscoveryEndpoint, AWIOperationMetadataEndpoint
from .operations.sprint_planning import SprintStatusOperation
from .operations.work_items import (
    BulkUpdateWorkItemsOperation,
    CreateWorkItemOperation,
)

urlpatterns = [
    # Discovery
    path(
        "awi/discover/",
        AWIDiscoveryEndpoint.as_view(),
        name="awi-discover",
    ),
    path(
        "awi/discover/<str:operation>/",
        AWIOperationMetadataEndpoint.as_view(),
        name="awi-operation-metadata",
    ),
    # Work Item Operations
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/awi/work-items/create",
        CreateWorkItemOperation.as_view(),
        name="awi-create-work-item",
    ),
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/awi/work-items/bulk-update",
        BulkUpdateWorkItemsOperation.as_view(),
        name="awi-bulk-update-work-items",
    ),
    # Sprint/Cycle Operations
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/awi/cycles/<uuid:cycle_id>/status",
        SprintStatusOperation.as_view(),
        name="awi-sprint-status",
    ),
]
