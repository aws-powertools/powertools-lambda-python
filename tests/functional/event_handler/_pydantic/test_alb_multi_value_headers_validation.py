from __future__ import annotations

import base64
import json
from typing import Annotated

import pytest
from pydantic import BaseModel

from aws_lambda_powertools.event_handler import ALBResolver
from aws_lambda_powertools.event_handler.openapi.params import Body, File, Form, UploadFile
from tests.functional.utils import load_event


class EchoItem(BaseModel):
    hello: str


def _multi_value_event(content_type: str, body: str, *, header_name: str = "content-type", base64_encoded=False):
    # ALB with multi-value headers enabled sends only `multiValueHeaders`, with no `headers` key
    event = load_event("albMultiValueHeadersEvent.json")
    assert "headers" not in event
    event["httpMethod"] = "POST"
    event["path"] = "/echo"
    event["multiValueHeaders"][header_name] = [content_type]
    event["body"] = body
    event["isBase64Encoded"] = base64_encoded
    return event


def _single_value_event(multi_value_event: dict) -> dict:
    # the same request as ALB sends it with multi-value headers disabled
    event = dict(multi_value_event)
    event["headers"] = {name: values[-1] for name, values in event.pop("multiValueHeaders").items()}
    event["queryStringParameters"] = {}
    event.pop("multiValueQueryStringParameters")
    return event


@pytest.mark.parametrize("header_name", ["content-type", "Content-Type"])
def test_alb_multi_value_headers_url_encoded_form(header_name):
    # GIVEN an ALB resolver with validation and a route taking form fields
    app = ALBResolver(enable_validation=True)

    @app.post("/echo")
    def echo(name: Annotated[str, Form()], tags: Annotated[list[str], Form()]):
        return {"name": name, "tags": tags}

    # WHEN resolving a URL-encoded form sent by an ALB with multi-value headers enabled
    event = _multi_value_event(
        "application/x-www-form-urlencoded",
        "name=powertools&tags=a&tags=b",
        header_name=header_name,
    )
    result = app(event, {})

    # THEN the form is parsed
    assert result["statusCode"] == 200
    assert json.loads(result["body"]) == {"name": "powertools", "tags": ["a", "b"]}


def test_alb_multi_value_headers_multipart_form():
    # GIVEN an ALB resolver with validation and a route taking a file and a form field
    app = ALBResolver(enable_validation=True)

    @app.post("/echo")
    def echo(file_data: Annotated[UploadFile, File()], title: Annotated[str, Form()]):
        return {"title": title, "filename": file_data.filename, "size": len(file_data)}

    # WHEN resolving a multipart/form-data body sent by an ALB with multi-value headers enabled
    boundary = "----PowertoolsBoundary"
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="title"\r\n\r\n'
        "My Document\r\n"
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file_data"; filename="doc.pdf"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
        "pdf content here\r\n"
        f"--{boundary}--\r\n"
    )
    event = _multi_value_event(
        f"multipart/form-data; boundary={boundary}",
        base64.b64encode(body.encode()).decode(),
        base64_encoded=True,
    )
    result = app(event, {})

    # THEN the file and the field are parsed
    assert result["statusCode"] == 200
    assert json.loads(result["body"]) == {"title": "My Document", "filename": "doc.pdf", "size": 16}


def test_alb_multi_value_headers_json_body():
    # GIVEN an ALB resolver with validation and a route taking a JSON body
    app = ALBResolver(enable_validation=True)

    @app.post("/echo")
    def echo(item: Annotated[EchoItem, Body()]):
        return item.model_dump()

    # WHEN resolving a JSON body sent by an ALB with multi-value headers enabled
    result = app(_multi_value_event("application/json", '{"hello": "world"}'), {})

    # THEN the body is still parsed as JSON
    assert result["statusCode"] == 200
    assert json.loads(result["body"]) == {"hello": "world"}


@pytest.mark.parametrize(
    ("content_type", "body"),
    [
        ("application/x-www-form-urlencoded", "name=powertools&tags=a"),
        ("Application/X-WWW-Form-Urlencoded", "name=powertools&tags=a"),
        ("application/x-www-form-urlencoded; charset=utf-8", "name=powertools&tags=a"),
        ("application/json", '{"name": "powertools", "tags": ["a"]}'),
        ("application/json", "name=powertools&tags=a"),
    ],
)
def test_alb_multi_value_headers_same_response_as_single_value(content_type, body):
    # GIVEN an ALB resolver with validation and a route taking form fields
    app = ALBResolver(enable_validation=True)

    @app.post("/echo")
    def echo(name: Annotated[str, Form()], tags: Annotated[list[str], Form()]):
        return {"name": name, "tags": tags}

    # WHEN the same request arrives with multi-value headers enabled and disabled
    multi_value_event = _multi_value_event(content_type, body)
    single_value_result = app(_single_value_event(multi_value_event), {})
    multi_value_result = app(multi_value_event, {})

    # THEN both get the same status and body
    assert multi_value_result["statusCode"] == single_value_result["statusCode"]
    assert json.loads(multi_value_result["body"]) == json.loads(single_value_result["body"])


def test_alb_multi_value_headers_other_content_types_keep_json_parsing():
    # GIVEN an ALB resolver with validation and a route taking a JSON body
    app = ALBResolver(enable_validation=True)

    @app.post("/echo")
    def echo(item: Annotated[EchoItem, Body()]):
        return item.model_dump()

    # WHEN an ALB with multi-value headers enabled sends a JSON body with a non-form, non-JSON content type
    result = app(_multi_value_event("text/plain", '{"hello": "world"}'), {})

    # THEN the body is parsed as JSON, as in previous releases
    assert result["statusCode"] == 200
    assert json.loads(result["body"]) == {"hello": "world"}
