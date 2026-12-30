import pytest

from aws_lambda_powertools.utilities.parser import ValidationError, parse
from aws_lambda_powertools.utilities.parser.models import AppSyncResolverEventModel
from tests.functional.utils import load_event


def test_appsync_event_model_parses_successfully():
    """
    Validate that a valid AppSync resolver event is correctly parsed by the model.
    """
    event = load_event("appsync_resolver_event.json")
    parsed_event = parse(event=event, model=AppSyncResolverEventModel)

    assert parsed_event.arguments["page"] == 2
    assert parsed_event.identity.username == "mike"
    assert parsed_event.request.headers["host"]
    assert parsed_event.info.fieldName == "locations"
    assert parsed_event.info.parentTypeName == "Merchant"


@pytest.mark.parametrize(
    "previous_result",
    [
        {"id": "1"},
        [{"id": "1"}, {"id": "2"}],
        "value",
        None,
    ],
)
def test_appsync_event_model_parses_previous_result(previous_result):
    """
    Validate that the result of the previous pipeline function is parsed whatever JSON value it is.
    """
    event = load_event("appSyncDirectResolver.json")
    event["prev"] = {"result": previous_result}

    parsed_event = parse(event=event, model=AppSyncResolverEventModel)

    assert parsed_event.prev.result == previous_result


def test_appsync_event_model_invalid_payload_raises():
    """
    Validate that parsing an invalid AppSync resolver event payload raises a ValidationError.
    """
    invalid_event = {"invalid": "event"}
    with pytest.raises(ValidationError):
        parse(event=invalid_event, model=AppSyncResolverEventModel)
