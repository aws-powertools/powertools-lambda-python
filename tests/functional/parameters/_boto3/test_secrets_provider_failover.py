from __future__ import annotations

import logging
import time
from unittest.mock import Mock, call

import boto3
import pytest
from botocore.config import Config
from botocore.exceptions import (
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    NoCredentialsError,
    ReadTimeoutError,
)
from botocore.stub import Stubber

from aws_lambda_powertools.utilities.parameters import (
    GetParameterError,
    GetSecretError,
    SecretsProvider,
    TransformParameterError,
)
from aws_lambda_powertools.utilities.parameters.exceptions import SetSecretError

PRIMARY = "us-east-1"
BACKUP = "us-west-2"
ENDPOINT = f"https://secretsmanager.{PRIMARY}.amazonaws.com"


def sdk_error(code="InternalServiceError", status=500, operation="GetSecretValue"):
    return ClientError(
        {"Error": {"Code": code, "Message": "synthetic error"}, "ResponseMetadata": {"HTTPStatusCode": status}},
        operation,
    )


@pytest.fixture
def session():
    return boto3.Session(region_name=PRIMARY, aws_access_key_id="testing", aws_secret_access_key="testing")


@pytest.fixture
def clients(session, mocker):
    primary = session.client("secretsmanager")
    backup = session.client("secretsmanager", region_name=BACKUP)
    factory = mocker.patch.object(session, "client", side_effect=[primary, backup])
    return primary, backup, factory


def test_primary_success_does_not_create_backup(session, clients, caplog):
    primary, _, factory = clients
    provider = SecretsProvider(boto3_session=session, failover_region=BACKUP)
    with Stubber(primary) as stubber:
        stubber.add_response("get_secret_value", {"SecretString": "synthetic-value"}, {"SecretId": "private-name"})
        with caplog.at_level(logging.DEBUG, logger="aws_lambda_powertools.utilities.parameters.secrets"):
            assert provider.get("private-name") == "synthetic-value"
    factory.assert_called_once()
    assert PRIMARY in caplog.text
    assert "private-name" not in caplog.text
    assert "synthetic-value" not in caplog.text


def test_disabled_by_default(session, clients):
    primary, _, factory = clients
    provider = SecretsProvider(boto3_session=session)
    with Stubber(primary) as stubber:
        stubber.add_client_error("get_secret_value", "InternalServiceError", http_status_code=500)
        with pytest.raises(GetParameterError, match="InternalServiceError"):
            provider.get("key")
    factory.assert_called_once()


@pytest.mark.parametrize(
    "error",
    [
        sdk_error(),
        sdk_error("ServiceUnavailable", 503),
        sdk_error("ThrottlingException", 400),
        sdk_error("Throttling", 400),
        sdk_error("TooManyRequestsException", 429),
        ConnectTimeoutError(endpoint_url=ENDPOINT),
        ReadTimeoutError(endpoint_url=f"{ENDPOINT}/"),
        EndpointConnectionError(endpoint_url=ENDPOINT),
    ],
)
def test_transient_errors_use_backup_once(session, clients, error, caplog):
    primary, backup, factory = clients
    primary.get_secret_value = Mock(side_effect=error)
    config = Config(region_name=PRIMARY, read_timeout=2, retries={"total_max_attempts": 2})
    provider = SecretsProvider(boto3_session=session, boto_config=config, failover_region=BACKUP)
    params = {"SecretId": "private-name", "VersionStage": "AWSPREVIOUS"}
    with Stubber(backup) as stubber:
        stubber.add_response("get_secret_value", {"SecretBinary": b"synthetic-value"}, params)
        with caplog.at_level(logging.DEBUG, logger="aws_lambda_powertools.utilities.parameters.secrets"):
            assert provider.get("private-name", VersionStage="AWSPREVIOUS") == b"synthetic-value"
    primary.get_secret_value.assert_called_once_with(**params)
    assert factory.call_args_list == [
        call("secretsmanager", config=config),
        call("secretsmanager", region_name=BACKUP, config=config),
    ]
    assert BACKUP in caplog.text
    assert "private-name" not in caplog.text
    assert "synthetic-value" not in caplog.text


@pytest.mark.parametrize(
    "error",
    [
        sdk_error("AccessDeniedException", 403),
        sdk_error("ResourceNotFoundException", 400),
        sdk_error("InvalidParameterException", 400),
        sdk_error("DecryptionFailure", 400),
        sdk_error("InvalidRequestException", 400),
        sdk_error("ThrottlingException", 400, "AssumeRole"),
        sdk_error("ServiceUnavailable", 503, "AssumeRoleWithWebIdentity"),
        EndpointConnectionError(endpoint_url="https://sts.us-east-1.amazonaws.com/"),
        NoCredentialsError(),
    ],
)
def test_permanent_and_credential_errors_do_not_fail_over(session, clients, error):
    primary, _, factory = clients
    primary.get_secret_value = Mock(side_effect=error)
    provider = SecretsProvider(boto3_session=session, failover_region=BACKUP)
    with pytest.raises(GetParameterError) as raised:
        provider.get("key")
    assert str(raised.value) == str(error)
    factory.assert_called_once()


def test_both_errors_are_available_and_next_request_retries_primary(session, clients):
    primary, backup, _ = clients
    first = sdk_error()
    second = sdk_error("AccessDeniedException", 403)
    primary.get_secret_value = Mock(side_effect=[first, {"SecretString": "recovered"}])
    backup.get_secret_value = Mock(side_effect=second)
    provider = SecretsProvider(boto3_session=session, failover_region=BACKUP)
    with pytest.raises(GetParameterError) as raised:
        provider.get("key")
    assert raised.value.__cause__ is first
    assert raised.value.failover_error is second
    assert BACKUP in str(raised.value)
    backup.get_secret_value.assert_called_once_with(SecretId="key")
    assert provider.get("key") == "recovered"


def test_already_wrapped_retrieval_error_keeps_its_cause(session):
    client = session.client("secretsmanager")
    original = GetParameterError("failure from custom client")
    original.__cause__ = sdk_error()
    client.get_secret_value = Mock(side_effect=original)
    provider = SecretsProvider(boto3_client=client)
    with pytest.raises(GetParameterError) as raised:
        provider.get("key")
    assert raised.value is original


def test_backup_client_creation_failure_preserves_errors_and_can_recover(session, clients):
    primary, backup, factory = clients
    first = sdk_error()
    setup_error = ValueError("synthetic client setup failure")
    factory.side_effect = [primary, setup_error, backup]
    primary.get_secret_value = Mock(side_effect=first)
    backup.get_secret_value = Mock(return_value={"SecretString": "recovered"})
    provider = SecretsProvider(boto3_session=session, failover_region=BACKUP)
    with pytest.raises(GetSecretError) as raised:
        provider.get("key")
    assert raised.value.__cause__ is first
    assert raised.value.failover_error is setup_error
    assert provider.get("key") == "recovered"
    assert primary.get_secret_value.call_count == 2
    backup.get_secret_value.assert_called_once_with(SecretId="key")


def test_fixed_endpoint_never_receives_a_second_regional_read(session, monkeypatch):
    monkeypatch.setenv("AWS_ENDPOINT_URL_SECRETS_MANAGER", "https://example.invalid")
    attempts = []

    def intercept(request, **kwargs):
        attempts.append(request.url)
        raise EndpointConnectionError(endpoint_url=request.url)

    session.events.register("before-send.secrets-manager.GetSecretValue", intercept)
    provider = SecretsProvider(
        boto3_session=session,
        boto_config=Config(retries={"total_max_attempts": 1}),
        failover_region=BACKUP,
    )
    for _ in range(2):
        with pytest.raises(GetSecretError) as raised:
            provider.get("key")
        assert isinstance(raised.value.__cause__, EndpointConnectionError)
        assert isinstance(raised.value.failover_error, ValueError)
        assert "endpoint" in str(raised.value.failover_error)
    assert attempts == ["https://example.invalid/"] * 2


def test_expired_replica_value_is_refreshed_from_primary(session, clients):
    primary, backup, _ = clients
    primary.get_secret_value = Mock(side_effect=[sdk_error(), {"SecretString": "primary"}])
    backup.get_secret_value = Mock(return_value={"SecretString": "replica"})
    provider = SecretsProvider(boto3_session=session, failover_region=BACKUP)
    assert provider.get("key", max_age=1) == "replica"
    assert provider.get("key", max_age=1) == "replica"
    time.sleep(1.05)
    assert provider.get("key", max_age=1) == "primary"
    backup.get_secret_value.assert_called_once()


def test_cached_failover_transforms_once_and_refreshes_from_primary(session, clients):
    primary, backup, factory = clients
    primary.get_secret_value = Mock(side_effect=[sdk_error(), {"SecretString": '{"version": 2}'}, sdk_error()])
    backup.get_secret_value = Mock(return_value={"SecretString": '{"version": 1}'})
    provider = SecretsProvider(boto3_session=session, failover_region=BACKUP)
    assert provider.get("key", transform="json", max_age=60) == {"version": 1}
    assert provider.get("key", transform="json") == {"version": 1}
    assert provider.get("key", transform="json", force_fetch=True) == {"version": 2}
    assert provider.get("key", transform="json") == {"version": 2}
    assert provider.get("key", VersionStage="AWSPREVIOUS") == '{"version": 1}'
    assert factory.call_count == 2
    assert primary.get_secret_value.call_count == 3
    assert backup.get_secret_value.call_count == 2


def test_max_age_zero_and_transform_failure_do_not_cache(session, clients):
    primary, backup, _ = clients
    primary.get_secret_value = Mock(side_effect=[sdk_error(), {"SecretString": "invalid"}, {"SecretString": "3"}])
    backup.get_secret_value = Mock(return_value={"SecretString": "1"})
    provider = SecretsProvider(boto3_session=session, failover_region=BACKUP)
    assert provider.get("key", transform="json", max_age=0) == 1
    with pytest.raises(TransformParameterError):
        provider.get("key", transform="json")
    assert provider.get("key", transform="json") == 3
    backup.get_secret_value.assert_called_once()


def test_replica_arn_only_changes_region_and_keeps_original_cache_key(session, clients):
    primary, backup, _ = clients
    arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:us-east-1/key-Ab12Cd"
    replica = "arn:aws:secretsmanager:us-west-2:123456789012:secret:us-east-1/key-Ab12Cd"
    primary.get_secret_value = Mock(side_effect=sdk_error())
    backup.get_secret_value = Mock(return_value={"SecretString": "value", "ARN": replica})
    provider = SecretsProvider(boto3_session=session, failover_region=BACKUP)
    assert provider.get(arn) == provider.get(arn) == "value"
    primary.get_secret_value.assert_called_once_with(SecretId=arn)
    backup.get_secret_value.assert_called_once_with(SecretId=replica)


@pytest.mark.parametrize(
    "metadata",
    [{}, {"ARN": "arn:aws:secretsmanager:us-west-2:123456789012:secret:orders-abcdef-000000"}],
    ids=["missing-arn", "different-arn"],
)
def test_ambiguous_arn_never_returns_or_caches_an_unverified_replica(session, clients, metadata):
    # A partial ARN can look complete when the name itself ends in a dash and six characters.
    arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:orders-abcdef"
    primary, backup, _ = clients
    first = sdk_error()
    primary.get_secret_value = Mock(side_effect=[first, {"SecretString": "primary"}])
    backup.get_secret_value = Mock(return_value={"SecretString": "unverified", **metadata})
    provider = SecretsProvider(boto3_session=session, failover_region=BACKUP)
    with pytest.raises(GetSecretError) as raised:
        provider.get(arn)
    assert raised.value.__cause__ is first
    assert isinstance(raised.value.failover_error, ValueError)
    assert "ARN" in str(raised.value.failover_error)
    assert provider.get(arn) == "primary"


@pytest.mark.parametrize(
    "arn",
    [
        "arn:aws:secretsmanager:us-east-1:123456789012:secret:partial",
        "arn:aws:secretsmanager:us-east-1:12345678901\u0662:secret:key-Ab12Cd",
        "arn:aws:secretsmanager:eu-west-1:123456789012:secret:key-Ab12Cd",
        "arn:aws-cn:secretsmanager:us-east-1:123456789012:secret:key-Ab12Cd",
    ],
)
def test_unsafe_arn_is_never_redirected(session, clients, arn):
    primary, _, factory = clients
    primary.get_secret_value = Mock(side_effect=sdk_error())
    provider = SecretsProvider(boto3_session=session, failover_region=BACKUP)
    with pytest.raises(GetParameterError, match="InternalServiceError"):
        provider.get(arn)
    factory.assert_called_once()


@pytest.mark.parametrize("region", ["", PRIMARY, "cn-north-1"])
def test_failover_requires_a_different_region_in_the_same_partition(session, region):
    with pytest.raises(ValueError, match="failover_region"):
        SecretsProvider(boto3_session=session, failover_region=region)


def test_custom_client_only_rejected_when_failover_requested(session):
    client = session.client("secretsmanager")
    assert SecretsProvider(boto3_client=client).client is client
    with pytest.raises(ValueError, match="boto3_client"):
        SecretsProvider(boto3_client=client, failover_region=BACKUP)


def test_batch_and_writes_remain_primary_only(session, clients):
    primary, _, factory = clients
    provider = SecretsProvider(boto3_session=session, failover_region=BACKUP)
    with Stubber(primary) as stubber:
        stubber.add_client_error("batch_get_secret_value", "InternalServiceError", http_status_code=500)
        stubber.add_client_error("put_secret_value", "InternalServiceError", http_status_code=500)
        with pytest.raises(GetSecretError):
            provider.get_multiple(["key"])
        with pytest.raises(SetSecretError):
            provider.set("key", "value")
        stubber.assert_no_pending_responses()
    factory.assert_called_once()


def test_sdk_exhausts_retries_before_switching_regions(session):
    # Exercise botocore's retry loop without sending the signed requests over the network.
    attempts = []

    def intercept(request, **kwargs):
        attempts.append(request.url)
        raise EndpointConnectionError(endpoint_url=request.url)

    session.events.register("before-send.secrets-manager.GetSecretValue", intercept)
    provider = SecretsProvider(
        boto3_session=session,
        boto_config=Config(region_name=PRIMARY, retries={"mode": "standard", "total_max_attempts": 2}),
        failover_region=BACKUP,
    )
    with pytest.raises(GetSecretError) as raised:
        provider.get("key")
    assert isinstance(raised.value.__cause__, EndpointConnectionError)
    assert isinstance(raised.value.failover_error, EndpointConnectionError)
    assert attempts == [f"{ENDPOINT}/"] * 2 + [f"https://secretsmanager.{BACKUP}.amazonaws.com/"] * 2
