from aws_lambda_powertools import Logger
from aws_lambda_powertools.event_handler import HttpResolver, Response
from aws_lambda_powertools.event_handler.middlewares import NextMiddleware

logger = Logger()
app = HttpResolver()


def request_scoped_logging(app: HttpResolver, next_middleware: NextMiddleware) -> Response:
    # One execution environment serves many requests at the same time,
    # so keys live in the request context, never in the shared Logger state
    request_id = app.current_event.headers.get("lambda-web-request-id")  # (1)!
    logger.thread_safe_append_keys(correlation_id=request_id)  # (2)!
    try:
        return next_middleware(app)
    finally:
        logger.thread_safe_clear_keys()  # (3)!


app.use(middlewares=[request_scoped_logging])


@app.get("/orders/<order_id>")
def get_order(order_id: str):
    logger.info("Fetching order", order_id=order_id)  # (4)!
    return {"order_id": order_id}
