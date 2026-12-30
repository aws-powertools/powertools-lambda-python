from __future__ import annotations

import json
from typing import Annotated

import pytest
from pydantic import BaseModel, Field

from aws_lambda_powertools.event_handler import VPCLatticeV2Resolver
from aws_lambda_powertools.event_handler.openapi.params import Body, Form, Header
from tests.functional.utils import load_event


class EchoItem(BaseModel):
    hello: str


class EchoNumber(BaseModel):
    hello: int


class EchoHeaders(BaseModel):
    userId: int
    request_id: str = Field(alias="X-Request-Id")


def test_vpclatticev2_validation_json_body_with_list_content_type():
    # GIVEN a V2 resolver with validation and a route taking a JSON body
    app = VPCLatticeV2Resolver(enable_validation=True)

    @app.post("/echo")
    def echo(item: Annotated[EchoItem, Body()]):
        return item.model_dump()

    # WHEN resolving the event captured from a VPC Lattice V2 target group, where content-type is a list
    result = app(load_event("vpcLatticeV2EventWithQueryString.json"), {})

    # THEN the body is parsed and validated like in any other resolver
    assert result["statusCode"] == 200
    assert json.loads(result["body"]) == {"hello": "world"}


def test_vpclatticev2_validation_form_body_with_list_content_type():
    # GIVEN a V2 resolver with validation and a route taking a form field
    app = VPCLatticeV2Resolver(enable_validation=True)

    @app.post("/echo")
    def echo(name: Annotated[str, Form()]):
        return {"name": name}

    # WHEN resolving a V2 event with a URL-encoded form body and the content-type as a list
    event = load_event("vpcLatticeV2EventWithQueryString.json")
    event["headers"]["content-type"] = ["application/x-www-form-urlencoded"]
    event["body"] = "name=powertools"
    result = app(event, {})

    # THEN the form is parsed
    assert result["statusCode"] == 200
    assert json.loads(result["body"]) == {"name": "powertools"}


def test_vpclatticev2_validation_rejects_invalid_json_body_with_list_content_type():
    # GIVEN a V2 resolver with validation and a route taking a JSON body
    app = VPCLatticeV2Resolver(enable_validation=True)

    @app.post("/echo")
    def echo(item: Annotated[EchoNumber, Body()]):
        return item.model_dump()

    # WHEN the body does not match the model
    result = app(load_event("vpcLatticeV2EventWithQueryString.json"), {})

    # THEN validation answers 422 instead of crashing on the header
    assert result["statusCode"] == 422


@pytest.mark.parametrize(
    ("user_header", "request_header"),
    [("userid", "x-request-id"), ("userId", "X-Request-Id")],
    ids=["lowercase", "same_casing_as_model"],
)
def test_vpclatticev2_validation_header_model_is_case_insensitive(user_header, request_header):
    # GIVEN a V2 resolver with validation and a header model with uppercase letters in a field name and in an alias
    app = VPCLatticeV2Resolver(enable_validation=True)

    @app.post("/echo")
    def echo(headers: Annotated[EchoHeaders, Header()]):
        return headers.model_dump()

    # WHEN the headers arrive in lowercase or in the same casing as the model
    event = load_event("vpcLatticeV2EventWithQueryString.json")
    event["headers"][user_header] = ["42"]
    event["headers"][request_header] = ["abc-123"]
    result = app(event, {})

    # THEN both fields are found, because header names are case-insensitive
    assert result["statusCode"] == 200
    assert json.loads(result["body"]) == {"userId": 42, "request_id": "abc-123"}
