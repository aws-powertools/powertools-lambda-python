from os import getenv

from aws_lambda_powertools.utilities.idempotency import DynamoDBPersistenceLayer, IdempotencyConfig, idempotent
from aws_lambda_powertools.utilities.typing import LambdaContext

SEVEN_DAYS = 7 * 24 * 60 * 60

table = getenv("IDEMPOTENCY_TABLE") or ""
persistence_layer = DynamoDBPersistenceLayer(table_name=table)
config = IdempotencyConfig(
    event_key_jmespath="body.id",
    payload_validation_jmespath="body.data",
    expires_after_seconds=SEVEN_DAYS,
    raise_on_no_idempotency_key=True,
)


@idempotent(persistence_store=persistence_layer, config=config)
def lambda_handler(event: dict, context: LambdaContext) -> dict[str, int | str]:
    data = (event.get("body") or {}).get("data") or {}
    print({"created": data.get("name") or ""})

    return {"statusCode": 200, "resource_id": "res_1"}
