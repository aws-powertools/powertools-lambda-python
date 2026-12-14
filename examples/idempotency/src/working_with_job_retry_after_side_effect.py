from dataclasses import dataclass
from os import getenv

from aws_lambda_powertools.utilities.idempotency import DynamoDBPersistenceLayer, IdempotencyConfig, idempotent_function
from aws_lambda_powertools.utilities.typing import LambdaContext

table = getenv("IDEMPOTENCY_TABLE") or ""
persistence_layer = DynamoDBPersistenceLayer(table_name=table)
config = IdempotencyConfig(event_key_jmespath="job_id", raise_on_no_idempotency_key=True)


@dataclass
class Job:
    job_id: str
    target: str


@idempotent_function(data_keyword_argument="job", persistence_store=persistence_layer, config=config)
def call_downstream_api(*, job: Job) -> dict[str, str]:
    return {"result_id": f"res-{job.job_id}"}


def record_success(job: Job, result: dict[str, str]) -> None:
    print({"job_id": job.job_id, "status": "DONE", "result_id": result.get("result_id") or ""})


def lambda_handler(event: dict, context: LambdaContext) -> dict[str, str]:
    config.register_lambda_context(context)

    job = Job(**event)
    result = call_downstream_api(job=job)
    record_success(job, result)

    return {"status": "DONE", "result_id": result.get("result_id") or ""}
