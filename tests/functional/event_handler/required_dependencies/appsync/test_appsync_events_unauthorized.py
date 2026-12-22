import copy

import pytest

from aws_lambda_powertools.event_handler import AppSyncEventsResolver
from aws_lambda_powertools.event_handler.events_appsync.exceptions import UnauthorizedException
from tests.functional.utils import load_event


class LambdaContext:
    def __init__(self):
        self.function_name = "test-func"
        self.memory_limit_in_mb = 128
        self.invoked_function_arn = "arn:aws:lambda:eu-west-1:809313241234:function:test-func"
        self.aws_request_id = "52fdfc07-2182-154f-163f-5f0f9a621d72"

    def get_remaining_time_in_millis(self) -> int:
        return 1000


@pytest.fixture(scope="module")
def lambda_context() -> LambdaContext:
    return LambdaContext()


@pytest.fixture(scope="module")
def mock_event():
    return load_event("appSyncEventsEvent.json")


def test_publish_events_throw_unauthorized_exception_without_aggregate(lambda_context, mock_event):
    """UnauthorizedException raised in a per-event resolver must not be swallowed.

    When aggregate=False, each event is handled independently and any other exception is
    turned into a per-event error payload. Authorization failures are the exception: they
    must fail the whole request, otherwise a denied caller receives a successful response.
    """
    # GIVEN a publish event with a single event
    mock_event["info"]["operation"] = "PUBLISH"
    mock_event["info"]["channel"]["path"] = "/default/test"
    mock_event["events"] = [
        {"id": "123", "payload": {"data": "test data"}},
    ]

    # GIVEN an AppSyncEventsResolver with a per-event resolver that denies access
    app = AppSyncEventsResolver()

    @app.on_publish(path="/default/*")
    def handle_events(payload):
        raise UnauthorizedException

    # WHEN we resolve the event
    # THEN the exception must propagate to the caller
    with pytest.raises(UnauthorizedException):
        app.resolve(mock_event, lambda_context)


def test_async_publish_events_throw_unauthorized_exception_without_aggregate(lambda_context, mock_event):
    """UnauthorizedException raised in an async per-event resolver must not be swallowed."""
    # GIVEN a publish event with a single event
    mock_event["info"]["operation"] = "PUBLISH"
    mock_event["info"]["channel"]["path"] = "/default/test"
    mock_event["events"] = [
        {"id": "123", "payload": {"data": "test data"}},
    ]

    # GIVEN an AppSyncEventsResolver with an async per-event resolver that denies access
    app = AppSyncEventsResolver()

    @app.async_on_publish(path="/default/*")
    async def handle_events(payload):
        raise UnauthorizedException

    # WHEN we resolve the event
    # THEN the exception must propagate to the caller
    with pytest.raises(UnauthorizedException):
        app.resolve(mock_event, lambda_context)


def test_publish_events_throw_unauthorized_exception_with_multiple_events(lambda_context, mock_event):
    """A single denied event must fail the whole batch, even when other events succeed."""
    # GIVEN a publish event with two events
    mock_event["info"]["operation"] = "PUBLISH"
    mock_event["info"]["channel"]["path"] = "/default/test"
    mock_event["events"] = [
        {"id": "123", "payload": {"data": "test data"}},
        {"id": "456", "payload": {"data": "more test data"}},
    ]

    # GIVEN an AppSyncEventsResolver that allows the first event and denies the second one
    app = AppSyncEventsResolver()
    calls = []

    @app.on_publish(path="/default/*")
    def handle_events(payload):
        calls.append(payload)
        if len(calls) == 2:
            raise UnauthorizedException
        return {"processed": True}

    # WHEN we resolve the event
    # THEN the exception must propagate to the caller
    with pytest.raises(UnauthorizedException):
        app.resolve(mock_event, lambda_context)


def test_publish_clears_context_when_unauthorized_raised(lambda_context, mock_event):
    # GIVEN an AppSyncEventsResolver that sets context on one event and denies the next
    publish_event = copy.deepcopy(mock_event)
    publish_event["info"]["operation"] = "PUBLISH"
    publish_event["info"]["channel"]["path"] = "/default/test"
    publish_event["events"] = [
        {"id": "123", "payload": {"data": "test data"}},
        {"id": "456", "payload": {"data": "more test data"}},
    ]

    app = AppSyncEventsResolver()
    calls = []

    @app.on_publish(path="/default/*")
    def handle_events(payload):
        calls.append(payload)
        if len(calls) == 1:
            app.append_context(user_id="12345")
            return {"processed": True}
        if len(calls) == 2:
            raise UnauthorizedException
        return dict(app.context)

    # WHEN the failing batch invocation runs
    with pytest.raises(UnauthorizedException):
        app.resolve(publish_event, lambda_context)

    # THEN context is cleared and not leaked into the next invocation
    assert app.context == {}

    next_event = copy.deepcopy(mock_event)
    next_event["info"]["operation"] = "PUBLISH"
    next_event["info"]["channel"]["path"] = "/default/test"
    next_event["events"] = [{"id": "789", "payload": {"data": "next invocation"}}]
    next_result = app.resolve(next_event, lambda_context)
    assert next_result == {"events": [{"id": "789", "payload": {}}]}


def test_subscribe_clears_context_when_unauthorized_raised(lambda_context, mock_event):
    # GIVEN a subscribe event where the handler appends context before denying access
    subscribe_event = copy.deepcopy(mock_event)
    subscribe_event["info"]["operation"] = "SUBSCRIBE"
    subscribe_event["info"]["channel"]["path"] = "/default/test"

    app = AppSyncEventsResolver()

    @app.on_subscribe(path="/default/*")
    def handle_subscribe():
        app.append_context(user_id="12345")
        raise UnauthorizedException

    # WHEN resolving raises UnauthorizedException
    with pytest.raises(UnauthorizedException):
        app.resolve(subscribe_event, lambda_context)

    # THEN context must still be cleared
    assert app.context == {}


def test_resolve_clears_context_when_event_setup_raises(lambda_context):
    # GIVEN an AppSyncEventsResolver with pre-populated context
    app = AppSyncEventsResolver()
    app.append_context(user_id="12345")

    # WHEN resolving an invalid event fails during event setup / inspection
    with pytest.raises((AttributeError, KeyError, TypeError, ValueError)):
        app.resolve({}, lambda_context)

    # THEN pre-populated context must still be cleared
    assert app.context == {}
