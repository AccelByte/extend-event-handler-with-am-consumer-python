# Copyright (c) 2025-2026 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

import json
from logging import Logger
from typing import Dict, Optional

import grpc
from accelbyte_py_sdk import AccelByteSDK
import accelbyte_py_sdk.api.cloudsave as cloudsave_service
import accelbyte_py_sdk.api.cloudsave.models as cloudsave_models

from google.protobuf.empty_pb2 import Empty

import observability as obs
from observability import attributes as attr

from async_messaging.consumer_service_pb2 import ReceivedMessage, DESCRIPTOR
from async_messaging.consumer_service_pb2_grpc import AsyncMessagingConsumerServiceServicer


# Message metadata keys.
METADATA_PLAYER_ID = "PlayerId"
# Carries the AGS trace ID. It is not the OTel trace ID.
METADATA_TRACE_ID = "TraceId"


class CloudSaveStoreError(Exception):
    """Storing the record in CloudSave failed."""

    def __init__(self, message: str, error_type: str) -> None:
        super().__init__(message)
        # The AGS SDK returns errors as objects rather than raising them; error.type reports the
        # SDK's own type name, not this wrapper's.
        self.error_type = error_type


class AsyncMessagingHandlerService(AsyncMessagingConsumerServiceServicer):
    full_name: str = DESCRIPTOR.services_by_name[
        "AsyncMessagingConsumerService"
    ].full_name

    def __init__(
        self,
        namespace: str,
        store_enabled: bool = False,
        sdk: Optional[AccelByteSDK] = None,
        logger: Optional[Logger] = None,
    ) -> None:
        self.namespace = namespace
        self.store_enabled = store_enabled
        self.sdk = sdk
        self.logger = logger if logger is not None else obs.get_logger(__name__)

    async def onMessage(self, request: ReceivedMessage, context) -> Empty:
        with obs.bind(**self._tag_message(request)):
            # The body is not logged: it is message content, which may hold player data.
            self.logger.info("received message")

            player_id = request.metadata.get(METADATA_PLAYER_ID)
            if player_id:
                if self.store_enabled:
                    try:
                        event = json.loads(request.body)
                    except json.JSONDecodeError as exc:
                        # Recorded and logged once, here, where the failure is handled. The abort
                        # detail is a constant: the error text is on the span and the log line.
                        obs.record_error(
                            self.logger, exc, "failed to unmarshal PlayerJoinedEvent"
                        )
                        await context.abort(
                            grpc.StatusCode.INTERNAL,
                            "failed to unmarshal PlayerJoinedEvent",
                        )
                        return Empty()

                    body = cloudsave_models.ModelsGameRecordRequest.create(dict_=event)
                    key = f"player_joined_event_{player_id}"

                    self.logger.info(
                        "storing PlayerJoinedEvent to CloudSave",
                        extra={attr.AGS_NAMESPACE: self.namespace},
                    )
                    _, error = await cloudsave_service.admin_post_game_record_handler_v1_async(
                        body=body,
                        key=key,
                        namespace=self.namespace,
                        sdk=self.sdk,
                    )
                    if error:
                        obs.record_error(
                            self.logger,
                            CloudSaveStoreError(str(error), type(error).__name__),
                            "failed to store PlayerJoinedEvent to CloudSave",
                        )
                        await context.abort(
                            grpc.StatusCode.INTERNAL,
                            "failed to store PlayerJoinedEvent to CloudSave",
                        )
                        return Empty()
            else:
                self.logger.info("PlayerId not found in metadata")

        return Empty()

    @staticmethod
    def _tag_message(request: ReceivedMessage) -> Dict[str, str]:
        """Record the message's identity (topic, player, AGS trace ID) on the gRPC SERVER span,
        and return the same fields to bind onto every line logged for this message.

        When the producer put its trace context in the metadata, the producer's span is added
        as a link rather than a parent: the message is handled on its own schedule, not as part
        of the producer's request.
        """
        fields = {attr.MESSAGING_DESTINATION_NAME: request.topic}
        player_id = request.metadata.get(METADATA_PLAYER_ID)
        if player_id:
            fields[attr.AGS_USER_ID] = player_id
        trace_id = request.metadata.get(METADATA_TRACE_ID)
        if trace_id:
            fields[attr.AGS_TRACE_ID] = trace_id

        # The gRPC SERVER span, started by the instrumentation before this handler runs.
        span = obs.current_span()
        span.set_attributes(fields)
        link = obs.link_from_carrier(dict(request.metadata))
        if link.context.is_valid:
            span.add_link(link.context, link.attributes)

        return fields
