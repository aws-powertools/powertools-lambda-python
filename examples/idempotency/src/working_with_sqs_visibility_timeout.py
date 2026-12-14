from json import loads
from os import getenv

from aws_lambda_powertools.utilities.batch import BatchProcessor, EventType, process_partial_response
from aws_lambda_powertools.utilities.batch.types import PartialItemFailureResponse
from aws_lambda_powertools.utilities.data_classes.sqs_event import SQSRecord
from aws_lambda_powertools.utilities.idempotency import DynamoDBPersistenceLayer, IdempotencyConfig, idempotent_function
from aws_lambda_powertools.utilities.typing import LambdaContext

ONE_HOUR = 60 * 60

table = getenv("IDEMPOTENCY_TABLE") or ""
persistence_layer = DynamoDBPersistenceLayer(table_name=table)
config = IdempotencyConfig(
    event_key_jmespath="job_id",
    expires_after_seconds=ONE_HOUR,
    raise_on_no_idempotency_key=True,
)


@idempotent_function(data_keyword_argument="job", persistence_store=persistence_layer, config=config)
def call_downstream_api(*, job: dict[str, str]) -> dict[str, bool]:
    print({"job_id": job.get("job_id") or "", "target": job.get("target") or ""})

    return {"called": True}


def record_handler(record: SQSRecord) -> dict[str, bool]:
    return call_downstream_api(job=loads(record.body))


def lambda_handler(event: dict, context: LambdaContext) -> PartialItemFailureResponse:
    config.register_lambda_context(context)
    processor = BatchProcessor(event_type=EventType.SQS, raise_on_entire_batch_failure=False)

    return process_partial_response(event=event, record_handler=record_handler, processor=processor, context=context)
