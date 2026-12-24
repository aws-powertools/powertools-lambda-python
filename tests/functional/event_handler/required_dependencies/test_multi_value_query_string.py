from __future__ import annotations

import pytest

from aws_lambda_powertools.event_handler import (
    ALBResolver,
    APIGatewayHttpResolver,
    APIGatewayRestResolver,
    LambdaFunctionUrlResolver,
    VPCLatticeResolver,
    VPCLatticeV2Resolver,
)
from tests.functional.utils import load_event


@pytest.mark.parametrize(
    "resolver_class, event_file, name, expected",
    [
        # Repeated values: comma-joined (HTTP API), multiValue field (REST, ALB), list (VPC Lattice v2)
        (APIGatewayRestResolver, "apiGatewayProxyEvent.json", "parameter1", ["value1", "value2"]),
        (APIGatewayHttpResolver, "apiGatewayProxyV2Event.json", "parameter1", ["value1", "value2"]),
        (ALBResolver, "albMultiValueQueryStringEvent.json", "parameter1", ["value1", "value2"]),
        (VPCLatticeV2Resolver, "vpcLatticeV2EventWithQueryString.json", "QS1", ["value1", "value2"]),
        # Single values
        (ALBResolver, "albEvent.json", "query", ["1234ABCD"]),
        (VPCLatticeResolver, "vpcLatticeEventWithQueryString.json", "order-id", ["1"]),
        (VPCLatticeV2Resolver, "vpcLatticeV2EventWithQueryString.json", "single", ["one"]),
    ],
)
def test_get_multi_value_query_string_values_returns_values_for_every_event_source(
    resolver_class,
    event_file,
    name,
    expected,
):
    # GIVEN an event that carries the query string parameter in its source's own format
    app = resolver_class()
    event = load_event(event_file)
    observed = {}

    @app.route(".+", method=["GET", "POST", "PUT", "DELETE", "PATCH"])
    def handler():
        observed["values"] = app.current_event.get_multi_value_query_string_values(name)
        return {}

    # WHEN reading every value of the parameter
    app(event, {})

    # THEN the values are returned, not the empty default
    assert observed["values"] == expected


def test_get_multi_value_query_string_values_on_function_url_event():
    # GIVEN a Lambda Function URL request with a repeated query string parameter
    app = LambdaFunctionUrlResolver()
    event = load_event("lambdaFunctionUrlEvent.json")
    event["rawQueryString"] = "tag=a&tag=b"
    event["queryStringParameters"] = {"tag": "a,b"}
    observed = {}

    @app.route(".+", method=["GET", "POST", "PUT", "DELETE", "PATCH"])
    def handler():
        observed["values"] = app.current_event.get_multi_value_query_string_values("tag")
        return {}

    # WHEN reading every value of the parameter
    app(event, {})

    # THEN both values are returned
    assert observed["values"] == ["a", "b"]


def test_get_multi_value_query_string_values_missing_parameter_returns_default():
    # GIVEN an HTTP API request without the parameter
    app = APIGatewayHttpResolver()
    event = load_event("apiGatewayProxyV2Event.json")
    observed = {}

    @app.route(".+", method=["GET", "POST", "PUT", "DELETE", "PATCH"])
    def handler():
        observed["values"] = app.current_event.get_multi_value_query_string_values("missing", ["fallback"])
        return {}

    # WHEN reading a parameter that is not in the request
    app(event, {})

    # THEN the default values are returned
    assert observed["values"] == ["fallback"]


def test_get_multi_value_query_string_values_keeps_commas_in_vpc_lattice_v2_values():
    # GIVEN a VPC Lattice V2 event, which sends the values as a list, with commas inside the values
    app = VPCLatticeV2Resolver()
    event = load_event("vpcLatticeV2EventWithQueryString.json")
    event["queryStringParameters"] = {"city": ["Boston, MA", "Seattle, WA"]}
    observed = {}

    @app.route(".+", method=["GET", "POST", "PUT", "DELETE", "PATCH"])
    def handler():
        observed["values"] = app.current_event.get_multi_value_query_string_values("city")
        return {}

    # WHEN reading every value of the parameter
    app(event, {})

    # THEN each value is returned whole
    assert observed["values"] == ["Boston, MA", "Seattle, WA"]
