"""SchemaValidationMiddleware cases that need Pydantic; the others are in required_dependencies."""

from __future__ import annotations

import pytest
from pydantic import BaseModel

from aws_lambda_powertools.event_handler import APIGatewayRestResolver
from tests.functional.utils import load_event

# the middleware needs the validation extra; the pydantic-only session skips this file
pytest.importorskip("fastjsonschema")

from aws_lambda_powertools.event_handler.middlewares.schema_validation import SchemaValidationMiddleware  # noqa: E402


def test_schema_validation_middleware_accepts_pydantic_model_matching_outbound_schema(validation_schema):
    # GIVEN a route returning a Pydantic model that serializes to the outbound schema
    class Todo(BaseModel):
        status: str

    app = APIGatewayRestResolver()
    outbound_schema = {
        "type": "object",
        "properties": {"status": {"type": "string"}},
        "required": ["status"],
    }
    middleware = SchemaValidationMiddleware(inbound_schema=validation_schema, outbound_schema=outbound_schema)

    @app.post("/my/path", middlewares=[middleware])
    def post_lambda():
        return Todo(status="ok")

    # WHEN calling the event handler
    result = app(load_event("apigatewayeSchemaMiddlwareValidEvent.json"), {})

    # THEN the serialized JSON body is validated and passes
    assert result["statusCode"] == 200
    assert result["body"] == '{"status":"ok"}'
