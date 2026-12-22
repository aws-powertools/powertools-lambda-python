from aws_lambda_powertools.event_handler import HttpResolver
from aws_lambda_powertools.metrics import MetricUnit, single_metric

app = HttpResolver()


@app.post("/orders")
def create_order():
    # single_metric writes one EMF blob to stdout when the block ends,
    # independent from the other requests the environment is serving
    with single_metric(name="OrdersCreated", unit=MetricUnit.Count, value=1, namespace="MyApp") as metric:  # (1)!
        metric.add_dimension(name="environment", value="prod")
    return {"status": "created"}
