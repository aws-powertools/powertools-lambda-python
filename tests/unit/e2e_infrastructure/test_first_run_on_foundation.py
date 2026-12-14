"""What the first E2E run on the shared foundation taught us (#8992 follow-up), verified without AWS.

Functions write to a managed log group, so the log fetcher must ask Lambda for its name instead of assuming
`/aws/lambda/<function>`. Listeners added to the shared ALB take a while to accept traffic, so the Event Handler
stack waits for every listener port before handing the outputs to the tests.
"""

from __future__ import annotations

import socket
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from tests.e2e.event_handler import infrastructure as event_handler_infrastructure
from tests.e2e.event_handler.infrastructure import EventHandlerStack, wait_for_listener
from tests.e2e.utils.data_fetcher.logs import LogFetcher

# --- log group resolution -------------------------------------------------------------------------------------------


def _log_fetcher(lambda_config: dict) -> tuple[LogFetcher, MagicMock]:
    lambda_client = MagicMock(name="lambda")
    lambda_client.get_function_configuration.return_value = lambda_config
    log_client = MagicMock(name="logs")
    log_client.filter_log_events.return_value = {
        "events": [
            {"message": '{"level": "INFO", "location": "h:1", "message": "ok", "timestamp": "t", "service": "s"}'},
        ],
    }
    fetcher = LogFetcher(
        function_name="my-function",
        start_time=datetime(2026, 1, 1),
        log_client=log_client,
        lambda_client=lambda_client,
    )
    return fetcher, log_client


def test_log_fetcher_reads_the_managed_log_group_from_the_function():
    fetcher, log_client = _log_fetcher({"LoggingConfig": {"LogGroup": "test314-logger-abc-BasicHandlerlg-XYZ"}})

    assert fetcher.log_group == "test314-logger-abc-BasicHandlerlg-XYZ"
    assert log_client.filter_log_events.call_args.kwargs["logGroupName"] == "test314-logger-abc-BasicHandlerlg-XYZ"


def test_log_fetcher_falls_back_to_the_default_log_group():
    fetcher, _ = _log_fetcher({"FunctionName": "my-function"})

    assert fetcher.log_group == "/aws/lambda/my-function"


# --- listener warm-up ------------------------------------------------------------------------------------------------


def test_wait_for_listener_returns_once_the_port_accepts_connections():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        _, port = server.getsockname()

        wait_for_listener("127.0.0.1", port, timeout_seconds=5, interval_seconds=0.1)


def test_wait_for_listener_times_out_when_the_port_keeps_refusing():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        _, closed_port = probe.getsockname()

    with pytest.raises(TimeoutError, match=f"127.0.0.1:{closed_port}"):
        wait_for_listener("127.0.0.1", closed_port, timeout_seconds=0.3, interval_seconds=0.05)


def test_event_handler_deploy_waits_for_every_alb_listener(aws_session):
    outputs = {
        "ALBDnsName": "alb.example.com",
        "ALBBasicListenerPort": "8140",
        "ALBMultiValueHeaderListenerPort": "8141",
        "ALBBasicWithoutBodyListenerPort": "8142",
        "APIGatewayHTTPUrl": "https://example.com",
    }
    with (
        patch.object(event_handler_infrastructure.BaseInfrastructure, "deploy", return_value=outputs),
        patch.object(event_handler_infrastructure, "wait_for_listener") as wait,
    ):
        assert EventHandlerStack().deploy() == outputs

    assert sorted(call.args for call in wait.call_args_list) == [
        ("alb.example.com", 8140),
        ("alb.example.com", 8141),
        ("alb.example.com", 8142),
    ]


# --- what is slow versus what is stuck ------------------------------------------------------------------------------


def test_delete_leaves_a_slow_but_progressing_deletion_to_finish(aws_session, cfn, caplog):
    from botocore.exceptions import WaiterError

    from tests.e2e.idempotency_redis.infrastructure import IdempotencyRedisServerlessStack

    cfn.get_waiter.return_value.wait.side_effect = WaiterError(
        name="stack_delete_complete",
        reason="Max attempts exceeded",
        last_response={},
    )
    cfn.describe_stack_events.return_value = {
        "StackEvents": [  # newest first, as CloudFormation returns them
            {
                "LogicalResourceId": "the-stack",
                "ResourceType": "AWS::CloudFormation::Stack",
                "ResourceStatus": "DELETE_IN_PROGRESS",
            },
            {
                "LogicalResourceId": "Fn",
                "ResourceType": "AWS::Lambda::Function",
                "ResourceStatus": "DELETE_IN_PROGRESS",
            },
            {"LogicalResourceId": "Role", "ResourceType": "AWS::IAM::Role", "ResourceStatus": "DELETE_COMPLETE"},
            {"LogicalResourceId": "Role", "ResourceType": "AWS::IAM::Role", "ResourceStatus": "DELETE_IN_PROGRESS"},
            {"LogicalResourceId": "Fn", "ResourceType": "AWS::Lambda::Function", "ResourceStatus": "CREATE_COMPLETE"},
        ],
    }

    with caplog.at_level("WARNING"):
        IdempotencyRedisServerlessStack().delete(timeout_seconds=30)  # no exception: slow is not stuck

    message = caplog.text
    assert "is still deleting after 30s" in message
    assert "Still deleting: ['Fn (AWS::Lambda::Function)']" in message
    assert "Role" not in message
    assert "the-stack" not in message


def test_delete_still_fails_when_nothing_is_progressing(aws_session, cfn):
    from botocore.exceptions import WaiterError

    from tests.e2e.idempotency_redis.infrastructure import IdempotencyRedisServerlessStack

    cfn.get_waiter.return_value.wait.side_effect = WaiterError(
        name="stack_delete_complete",
        reason="Max attempts exceeded",
        last_response={},
    )
    cfn.describe_stack_events.return_value = {"StackEvents": []}

    with pytest.raises(RuntimeError, match="Failed resources: none reported. Still deleting: none"):
        IdempotencyRedisServerlessStack().delete(timeout_seconds=30)


def test_http_fetcher_sets_a_timeout_so_a_dropped_connection_is_retried_not_waited_on():
    from unittest.mock import patch as mock_patch

    from requests import Request

    from tests.e2e.utils.data_fetcher import common

    with mock_patch.object(common.requests, "Session") as session_cls:
        common.get_http_response(Request("GET", "http://alb.example.com:8140/todos"))

    assert session_cls.return_value.send.call_args.kwargs["timeout"] == (10, 30)
