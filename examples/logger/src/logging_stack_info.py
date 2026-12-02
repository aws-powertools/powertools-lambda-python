from aws_lambda_powertools import Logger
from aws_lambda_powertools.utilities.typing import LambdaContext

logger = Logger()


def charge_customer(order_id: str) -> None:
    logger.info("Charging customer", order_id=order_id, stack_info=True)


def lambda_handler(event: dict, context: LambdaContext) -> str:
    charge_customer(order_id=event["order_id"])

    return "hello world"
