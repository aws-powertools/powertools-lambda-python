"""Snapshot tests for the generated OpenAPI document (#9074).

Every application under ``examples/event_handler_rest/src`` that exposes an ``app`` with routes, plus one
application built here that uses what the examples don't, has its ``get_openapi_json_schema()`` output frozen
under ``snapshots/openapi/``. A change anywhere in the OpenAPI code that alters the document fails here first.

To refresh the snapshots on purpose, after reviewing the diff:

    POWERTOOLS_UPDATE_SNAPSHOTS=1 uv run pytest tests/functional/event_handler/_pydantic/test_openapi_snapshots.py
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import sys
from enum import Enum
from pathlib import Path
from typing import Annotated, Literal

import pytest
from pydantic import BaseModel, Field

from aws_lambda_powertools.event_handler import APIGatewayRestResolver
from aws_lambda_powertools.event_handler.api_gateway import Router
from aws_lambda_powertools.event_handler.openapi.models import APIKey, APIKeyIn, Contact, License, Server
from aws_lambda_powertools.event_handler.openapi.params import Body, Cookie, Header, Query
from aws_lambda_powertools.event_handler.openapi.params import Path as PathParam

REPO_ROOT = Path(__file__).resolve().parents[4]
EXAMPLES_DIR = REPO_ROOT / "examples" / "event_handler_rest" / "src"
SNAPSHOTS_DIR = Path(__file__).parent / "snapshots" / "openapi"
UPDATE_SNAPSHOTS = os.environ.get("POWERTOOLS_UPDATE_SNAPSHOTS") == "1"

# Examples that cannot build a document in a test: they read files or need extras the suite does not install.
EXCLUDED_EXAMPLES = {
    "binary_responses.py",  # reads a logo from disk at import
    "openapi_merge_full_config.py",  # merge examples point at paths that only exist in the docs narrative
    "openapi_merge_resolver.py",
    "openapi_merge_standalone.py",
}

# A docs example is a snapshot candidate when it touches the OpenAPI surface.
OPENAPI_MARKERS = (
    "enable_swagger",
    "get_openapi",
    "Query(",
    "Body(",
    "Header(",
    "Path(",
    "Form(",
    "File(",
    "responses=",
    "tags=",
    "security=",
    "configure_openapi",
    "include_router",
    "enable_validation=True",
)


@pytest.fixture(autouse=True)
def _isolate_logging_state():
    """Importing an example creates `Logger()` instances, which mark the shared stdlib logger as configured.

    A later test that builds `Logger(stream=...)` for the same service would then inherit that state and never get
    its own handler, so every logger created during a test here is removed afterwards.
    """
    manager = logging.Logger.manager
    loggers_before = set(manager.loggerDict)
    root_handlers = list(logging.root.handlers)
    yield
    for name in set(manager.loggerDict) - loggers_before:
        created = manager.loggerDict[name]
        if isinstance(created, logging.Logger):
            for handler in list(created.handlers):
                created.removeHandler(handler)
        del manager.loggerDict[name]
    logging.root.handlers[:] = root_handlers


def _example_files() -> list[Path]:
    return sorted(
        path
        for path in EXAMPLES_DIR.glob("*.py")
        if path.name not in EXCLUDED_EXAMPLES and any(marker in path.read_text() for marker in OPENAPI_MARKERS)
    )


def _load_example_app(path: Path):
    """Import a docs example in isolation and return its resolver, or skip when its extras are not installed."""
    module_name = f"openapi_snapshot_example_{path.stem}"
    sys.modules.pop(module_name, None)
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # some examples import a sibling module (split_route imports split_route_module), so the folder must be importable
    sys.path.insert(0, str(EXAMPLES_DIR))
    try:
        spec.loader.exec_module(module)
    except ImportError as exc:  # an optional dependency the current session does not install
        pytest.skip(f"{path.name} needs an extra that is not installed: {exc}")
    finally:
        sys.path.remove(str(EXAMPLES_DIR))
    app = getattr(module, "app", None)
    if app is None or not hasattr(app, "get_openapi_json_schema"):
        pytest.skip(f"{path.name} does not expose a resolver named app")
    return app


def _canonical(document: str) -> str:
    """The document with sorted keys and fixed indentation, so a diff shows the change and nothing else."""
    return json.dumps(json.loads(document), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _assert_matches_snapshot(name: str, document: str) -> None:
    snapshot = SNAPSHOTS_DIR / f"{name}.json"
    generated = _canonical(document)
    if UPDATE_SNAPSHOTS or not snapshot.exists():
        SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        snapshot.write_text(generated)
        if not UPDATE_SNAPSHOTS:
            pytest.fail(f"Snapshot {snapshot.name} did not exist and was created; review it and commit it")
        return
    assert generated == snapshot.read_text(), (
        f"The OpenAPI document for {name} changed. If the change is intended, review the diff and refresh with "
        "POWERTOOLS_UPDATE_SNAPSHOTS=1; otherwise the OpenAPI code regressed."
    )


@pytest.mark.parametrize("example", _example_files(), ids=lambda p: p.stem)
def test_docs_example_openapi_document_is_unchanged(example: Path):
    # GIVEN a docs example that builds an OpenAPI document
    app = _load_example_app(example)

    # WHEN generating the document with the defaults the example relies on
    try:
        document = app.get_openapi_json_schema()
    except ImportError as exc:  # a model needs an extra such as email-validator that this session does not install
        pytest.skip(f"{example.name} needs an extra that is not installed: {exc}")

    # THEN it is byte for byte the document we froze
    _assert_matches_snapshot(example.stem, document)


# --- an application covering the surface the docs examples don't ---------------------------------------------------


class Status(Enum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class Address(BaseModel):
    street: str
    city: str = Field(min_length=1, max_length=80)
    postcode: str | None = None


class Customer(BaseModel):
    """A customer, with a nested model, an enum and constrained fields."""

    id: int = Field(gt=0)
    name: str = Field(description="Full name", examples=["Ada Lovelace"])
    email: str | None = None
    status: Status = Status.ACTIVE
    tags: list[str] = Field(default_factory=list)
    address: Address | None = None


class ErrorResponse(BaseModel):
    code: str
    message: str


def _kitchen_sink_app() -> APIGatewayRestResolver:
    app = APIGatewayRestResolver(enable_validation=True)
    customers = Router()
    reports = Router()

    @customers.get("/", tags=["customers"], summary="List customers", description="Paginated listing")
    def list_customers(
        page: Annotated[int, Query(ge=1, description="Page number")] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = 20,
        status: Annotated[Status | None, Query()] = None,
        ids: Annotated[list[int] | None, Query()] = None,
        x_tenant_id: Annotated[str, Header(alias="X-Tenant-Id")] = "default",
        session: Annotated[str | None, Cookie()] = None,
    ) -> list[Customer]:
        return []

    @customers.get(
        "/<customer_id>",
        tags=["customers"],
        responses={404: {"description": "Not found", "content": {"application/json": {"model": ErrorResponse}}}},
    )
    def get_customer(customer_id: Annotated[int, PathParam(gt=0, description="Customer id")]) -> Customer:
        return Customer(id=customer_id, name="x")

    @customers.post("/", tags=["customers"], operation_id="createCustomer", deprecated=False)
    def create_customer(customer: Annotated[Customer, Body(embed=True)]) -> Customer:
        return customer

    @customers.put("/<customer_id>", tags=["customers"], include_in_schema=True)
    def replace_customer(customer_id: int, customer: Customer) -> Customer:
        return customer

    @customers.delete("/<customer_id>", tags=["customers"], response_description="Deleted")
    def delete_customer(customer_id: int) -> None:
        return None

    @reports.get("/daily", tags=["reports"], security=[{"apiKey": []}])
    def daily_report(fmt: Annotated[Literal["csv", "json"], Query(alias="format")] = "json") -> dict:
        return {}

    @app.get("/health", include_in_schema=False)
    def health() -> dict:
        return {"ok": True}

    app.include_router(customers, prefix="/customers")
    app.include_router(reports, prefix="/reports")
    return app


def test_kitchen_sink_openapi_document_is_unchanged():
    # GIVEN an application using the parts of the OpenAPI surface the docs examples don't
    app = _kitchen_sink_app()

    # WHEN generating the document with every metadata option set
    document = app.get_openapi_json_schema(
        title="Snapshot API",
        version="2.3.4",
        summary="Snapshot summary",
        description="Snapshot description",
        tags=["customers", "reports"],
        servers=[Server(url="https://api.example.com/{stage}", variables={"stage": {"default": "prod"}})],
        terms_of_service="https://example.com/terms",
        contact=Contact(name="Powertools", email="powertools@example.com"),
        license_info=License(name="MIT-0"),
        security_schemes={"apiKey": APIKey(name="x-api-key", in_=APIKeyIn.header)},
        openapi_extensions={"x-amazon-apigateway-request-validators": {"all": {"validateRequestBody": True}}},
    )

    # THEN it is byte for byte the document we froze
    _assert_matches_snapshot("kitchen_sink", document)
