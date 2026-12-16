from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from aws_lambda_powertools.utilities.batch import (
    AsyncBatchProcessor,
    BatchProcessor,
    EventType,
    ExceptionInfo,
    FailureResponse,
    SuccessResponse,
)
from aws_lambda_powertools.utilities.batch.exceptions import (
    SQSFifoCircuitBreakerError,
    SQSFifoMessageGroupCircuitBreakerError,
)

if TYPE_CHECKING:
    from aws_lambda_powertools.utilities.batch.base import BatchEventTypes
    from aws_lambda_powertools.utilities.batch.types import BatchSqsTypeModel

logger = logging.getLogger(__name__)


class SqsFifoPartialProcessor(BatchProcessor, AsyncBatchProcessor):
    """Process native partial responses from SQS FIFO queues.

    Stops processing records when the first record fails. The remaining records are reported as failed items.

    Async record handlers are supported. Unlike `AsyncBatchProcessor`, records are awaited one at a time and in
    order, as processing them concurrently would break the ordering guarantees of a FIFO queue.

    Example
    -------

    ## Process batch triggered by a FIFO SQS

    ```python
    import json

    from aws_lambda_powertools import Logger, Tracer
    from aws_lambda_powertools.utilities.batch import SqsFifoPartialProcessor, EventType, batch_processor
    from aws_lambda_powertools.utilities.data_classes.sqs_event import SQSRecord
    from aws_lambda_powertools.utilities.typing import LambdaContext


    processor = SqsFifoPartialProcessor()
    tracer = Tracer()
    logger = Logger()


    @tracer.capture_method
    def record_handler(record: SQSRecord):
        payload: str = record.body
        if payload:
            item: dict = json.loads(payload)
        ...

    @logger.inject_lambda_context
    @tracer.capture_lambda_handler
    @batch_processor(record_handler=record_handler, processor=processor)
    def lambda_handler(event, context: LambdaContext):
        return processor.response()
    ```
    """

    circuit_breaker_exc = (
        SQSFifoCircuitBreakerError,
        SQSFifoCircuitBreakerError("A previous record failed processing"),
        None,
    )

    group_circuit_breaker_exc = (
        SQSFifoMessageGroupCircuitBreakerError,
        SQSFifoMessageGroupCircuitBreakerError("A previous record from this message group failed processing"),
        None,
    )

    def __init__(
        self,
        model: BatchSqsTypeModel | None = None,
        skip_group_on_error: bool = False,
        logger: logging.Logger | None = None,
    ):
        """
        Initialize the SqsFifoProcessor.

        Parameters
        ----------
        model: BatchSqsTypeModel | None
            An optional model for batch processing.
        skip_group_on_error: bool
            Determines whether to exclusively skip messages from the MessageGroupID that encountered processing failures
            Default is False.
        logger: logging.Logger | None
            Optional Logger instance to output warnings with tracebacks for failed records.

        """
        self._skip_group_on_error: bool = skip_group_on_error
        self._current_group_id = None
        self._failed_group_ids: set[str] = set()
        super().__init__(EventType.SQS, model, logger=logger)

    def _process_record(self, record):
        failure_response = self._circuit_breaker_failure(record)
        if failure_response is not None:
            return failure_response

        return super()._process_record(record)

    def _circuit_breaker_failure(self, record: dict) -> FailureResponse | None:
        """
        Return a failure response when a previous record failed, or None when the record must be processed.
        """
        self._current_group_id = record.get("attributes", {}).get("MessageGroupId")

        # Short-circuits the process if:
        #     - There are failed messages, OR
        #     - The `skip_group_on_error` option is on, and the current message is part of a failed group.
        fail_entire_batch = bool(self.fail_messages) and not self._skip_group_on_error
        fail_group_id = self._skip_group_on_error and self._current_group_id in self._failed_group_ids
        if not (fail_entire_batch or fail_group_id):
            return None

        record_to_fail: BatchEventTypes
        try:
            record_to_fail = self._to_batch_type(record, event_type=self.event_type, model=self.model)
        except Exception:
            # The record never reaches the handler, so register it as a data class like other poison pills
            record_to_fail = self._to_batch_type(record, event_type=self.event_type)

        return self.failure_handler(
            record=record_to_fail,
            exception=self.group_circuit_breaker_exc if self._skip_group_on_error else self.circuit_breaker_exc,
        )

    def failure_handler(self, record, exception: ExceptionInfo) -> FailureResponse:
        # If we are failing a message and the `skip_group_on_error` is on, we store the failed group ID
        # This way, future messages with the same group ID will be failed automatically.
        if self._skip_group_on_error and self._current_group_id:
            self._failed_group_ids.add(self._current_group_id)

        return super().failure_handler(record, exception)

    def _clean(self):
        self._failed_group_ids.clear()
        self._current_group_id = None

        super()._clean()

    async def _async_process_record(self, record: dict) -> SuccessResponse | FailureResponse:
        failure_response = self._circuit_breaker_failure(record)
        if failure_response is not None:
            return failure_response

        # `BatchProcessor` comes first in the MRO and only supports sync record handlers,
        # so we reuse the async implementation explicitly.
        return await AsyncBatchProcessor._async_process_record(self, record)

    async def _async_process_records(self) -> list[tuple]:
        """
        Call instance's async handler for each record sequentially, to preserve the FIFO ordering.
        """
        return [await self._async_process_record(record) for record in self.records]
