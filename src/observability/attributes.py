# Copyright (c) 2023-2025 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

"""Single definition site for every attribute and log-field key this app uses.

Adding a key means adding it here — never a string literal at a call site. The keys are identical
to the other language versions of this app, so dashboards and queries work across all of them.
"""

# --- Tier 1: OpenTelemetry semantic conventions -------------------------------------------
#
# Most Tier 1 keys are set automatically by instrumentation (gRPC, httpx) and must not be set by
# hand. Only the ones the app genuinely owns are declared here.

ERROR_TYPE = "error.type"

DB_SYSTEM_NAME = "db.system.name"
DB_OPERATION_NAME = "db.operation.name"
DB_COLLECTION_NAME = "db.collection.name"

# The async messaging topic a message arrived on.
MESSAGING_DESTINATION_NAME = "messaging.destination.name"

# Declared explicitly rather than imported from a semconv module so the key does not move when
# the semconv package is upgraded.
DEPLOYMENT_ENVIRONMENT_NAME = "deployment.environment.name"

# --- Tier 2: ags.*, AGS platform identity --------------------------------------------------

AGS_NAMESPACE = "ags.namespace"
AGS_STUDIO_NAMESPACE = "ags.studio_namespace"
AGS_PUBLISHER_NAMESPACE = "ags.publisher_namespace"
AGS_USER_ID = "ags.user.id"
AGS_SESSION_ID = "ags.session.id"

# The AGS X-Ab-TraceID header. NOT the OTel trace ID; never emit it as the trace_id log field.
AGS_TRACE_ID = "ags.trace_id"

# --- Tier 3: extend.*, app domain ----------------------------------------------------------

EXTEND_APP_TYPE = "extend.app.type"
EXTEND_OPERATION = "extend.operation"

# --- App type values ------------------------------------------------------------------------

APP_TYPE_SERVICE_EXTENSION = "service-extension"
APP_TYPE_FUNCTION_OVERRIDE = "function-override"
APP_TYPE_EVENT_HANDLER = "event-handler"

# --- Registry ---------------------------------------------------------------------------------

#: Every key declared above. The hygiene test walks it to assert the key regex, uniqueness, and
#: non-collision with reserved platform labels.
REGISTRY = [
    ERROR_TYPE,
    DB_SYSTEM_NAME,
    DB_OPERATION_NAME,
    DB_COLLECTION_NAME,
    MESSAGING_DESTINATION_NAME,
    DEPLOYMENT_ENVIRONMENT_NAME,
    AGS_NAMESPACE,
    AGS_STUDIO_NAMESPACE,
    AGS_PUBLISHER_NAMESPACE,
    AGS_USER_ID,
    AGS_SESSION_ID,
    AGS_TRACE_ID,
    EXTEND_APP_TYPE,
    EXTEND_OPERATION,
]

#: Injected by the Extend platform. An app that sets one has it silently overwritten, so the
#: hygiene test fails the build instead.
RESERVED_PLATFORM_LABELS = [
    "environment_name",
    "product",
    "scenario",
    "union_namespace",
    "game_namespace",
    "app_name",
    "job",
    "instance",
]
