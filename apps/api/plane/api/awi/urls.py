# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.urls import path

from .discovery import AWIDiscoveryEndpoint, AWIOperationMetadataEndpoint

urlpatterns = [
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
]
