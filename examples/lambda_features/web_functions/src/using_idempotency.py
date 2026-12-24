from aws_lambda_powertools.event_handler import HttpResolver
from aws_lambda_powertools.utilities.idempotency import (
    DynamoDBPersistenceLayer,
    IdempotencyConfig,
    idempotent_function,
)

persistence = DynamoDBPersistenceLayer(table_name="IdempotencyTable")
config = IdempotencyConfig(event_key_jmespath="order_id")
app = HttpResolver()


@idempotent_function(data_keyword_argument="order", config=config, persistence_store=persistence)  # (1)!
def process_order(order: dict) -> dict:
    return {"order_id": order["order_id"], "status": "processed"}


@app.post("/orders")
def create_order():
    return process_order(order=app.current_event.json_body)
