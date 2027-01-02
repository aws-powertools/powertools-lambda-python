from __future__ import annotations

import base64
import json
import random
import string
import uuid
import warnings
from datetime import datetime, timedelta
from io import BytesIO
from typing import Any

import boto3
import pytest
from boto3.dynamodb.conditions import Key
from botocore import stub
from botocore.config import Config
from botocore.response import StreamingBody

from aws_lambda_powertools.shared import constants
from aws_lambda_powertools.utilities import parameters
from aws_lambda_powertools.utilities.parameters import AppConfigProvider, DynamoDBProvider, SecretsProvider, SSMProvider
from aws_lambda_powertools.utilities.parameters.base import (
    TRANSFORM_METHOD_MAPPING,
    BaseProvider,
    ExpirableValue,
)
from aws_lambda_powertools.utilities.parameters.exceptions import GetSecretError
from aws_lambda_powertools.warnings import PowertoolsDeprecationWarning, PowertoolsUserWarning


@pytest.fixture(scope="function")
def mock_name():
    # Parameter name must match [a-zA-Z0-9_.-/]+
    return "".join(random.choices(string.ascii_letters + string.digits + "_.-/", k=random.randrange(3, 200)))


@pytest.fixture(scope="function")
def mock_value():
    # Standard parameters can be up to 4 KB
    return "".join(random.choices(string.printable, k=random.randrange(100, 4000)))


@pytest.fixture(scope="function")
def mock_version():
    return random.randrange(1, 1000)


@pytest.fixture(scope="module")
def config():
    return Config(region_name="us-east-1")


@pytest.fixture
def mock_binary_value() -> str:
    return "ZXlKaGJHY2lPaUpJVXpJMU5pSXNJblI1Y0NJNklrcFhWQ0o5LmV5SnpkV0lpT2lJeE1qTTBOVFkzT0Rrd0lpd2libUZ0WlNJNklrcHZhRzRnUkc5bElpd2lhV0YwSWpveE5URTJNak01TURJeWZRLlNmbEt4d1JKU01lS0tGMlFUNGZ3cE1lSmYzNlBPazZ5SlZfYWRRc3N3NWMK"  # noqa: E501


class GetParametersStub(dict):
    """
    GetParameters response where an omitted `InvalidParameters` key reads as an empty list.

    The SSM SDK model requires `InvalidParameters` to have at least one entry, so an empty
    list fails `botocore.stub.Stubber` validation. AWS always returns the key, possibly
    empty, and the provider reads it directly, so we omit it when empty and fall back to
    an empty list on lookup.
    """

    def __missing__(self, key: str) -> list:
        if key == "InvalidParameters":
            return []
        raise KeyError(key)


def build_get_parameters_stub(
    params: dict[str, Any],
    invalid_parameters: list[str] | None = None,
) -> dict[str, list]:
    invalid_parameters = invalid_parameters or []
    version = random.randrange(1, 1000)
    stub = GetParametersStub(
        {
            "Parameters": [
                {
                    "Name": param,
                    "Type": "String",
                    "Value": value,
                    "Version": version,
                    # SSM only returns "Selector" for names requested with a version or label selector
                    "SourceResult": "string",
                    "LastModifiedDate": datetime(2015, 1, 1),
                    "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{param.lstrip('/')}",
                    "DataType": "string",
                }
                for param, value in params.items()
                if param not in invalid_parameters
            ],
        },
    )

    if invalid_parameters:
        stub["InvalidParameters"] = invalid_parameters

    return stub


def test_dynamodb_provider_get(mock_name, mock_value, config):
    """
    Test DynamoDBProvider.get() with a non-cached value
    """

    table_name = "TEST_TABLE"

    # Create a new provider
    provider = parameters.DynamoDBProvider(table_name, boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.table.meta.client)
    response = {"Item": {"id": {"S": mock_name}, "value": {"S": mock_value}}}
    expected_params = {"TableName": table_name, "Key": {"id": mock_name}}
    stubber.add_response("get_item", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name)

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_dynamodb_provider_get_default_config(monkeypatch, mock_name, mock_value):
    """
    Test DynamoDBProvider.get() without setting a config
    """

    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")

    table_name = "TEST_TABLE"

    # Create a new provider
    provider = parameters.DynamoDBProvider(table_name)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.table.meta.client)
    response = {"Item": {"id": {"S": mock_name}, "value": {"S": mock_value}}}
    expected_params = {"TableName": table_name, "Key": {"id": mock_name}}
    stubber.add_response("get_item", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name)

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_dynamodb_provider_get_missing_item(mock_name, config):
    table_name = "TEST_TABLE"
    provider = parameters.DynamoDBProvider(table_name, boto_config=config)

    with stub.Stubber(provider.table.meta.client) as stubber:
        stubber.add_response("get_item", {}, {"TableName": table_name, "Key": {"id": mock_name}})

        with pytest.raises(parameters.GetParameterError) as exc_info:
            provider.get(mock_name)

        assert str(exc_info.value) == f"Parameter '{mock_name}' not found in table '{table_name}'"
        stubber.assert_no_pending_responses()


def test_dynamodb_provider_get_cached(mock_name, mock_value, config):
    """
    Test DynamoDBProvider.get() with a cached value
    """

    table_name = "TEST_TABLE"

    # Create a new provider
    provider = parameters.DynamoDBProvider(table_name, boto_config=config)

    # Inject value in the internal store
    cache_key = provider._build_cache_key(name=mock_name)
    provider.add_to_cache(key=cache_key, value=mock_value, max_age=60)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.table.meta.client)
    stubber.activate()

    try:
        value = provider.get(mock_name)

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_dynamodb_provider_get_expired(mock_name, mock_value, config):
    """
    Test DynamoDBProvider.get() with a cached but expired value
    """

    table_name = "TEST_TABLE"

    # Create a new provider
    provider = parameters.DynamoDBProvider(table_name, boto_config=config)

    # Inject value in the internal store
    provider.store[(mock_name, None)] = ExpirableValue(mock_value, datetime.now() - timedelta(seconds=60))

    # Stub the boto3 client
    stubber = stub.Stubber(provider.table.meta.client)
    response = {"Item": {"id": {"S": mock_name}, "value": {"S": mock_value}}}
    expected_params = {"TableName": table_name, "Key": {"id": mock_name}}
    stubber.add_response("get_item", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name)

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_dynamodb_provider_get_sdk_options(mock_name, mock_value, config):
    """
    Test DynamoDBProvider.get() with SDK options
    """

    table_name = "TEST_TABLE"

    # Create a new provider
    provider = parameters.DynamoDBProvider(table_name, boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.table.meta.client)
    response = {"Item": {"id": {"S": mock_name}, "value": {"S": mock_value}}}
    expected_params = {"TableName": table_name, "Key": {"id": mock_name}, "ConsistentRead": True}
    stubber.add_response("get_item", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name, ConsistentRead=True)

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_dynamodb_provider_get_with_custom_client(mock_name, mock_value, config):
    """
    Test DynamoDBProvider.get() with SDK options
    """

    table_name = "TEST_TABLE"
    client = boto3.resource("dynamodb", config=config)
    table_resource_client = client.Table(table_name)

    # Create a new provider
    provider = parameters.DynamoDBProvider(table_name, boto3_client=client)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.table.meta.client)
    response = {"Item": {"id": {"S": mock_name}, "value": {"S": mock_value}}}
    expected_params = {"TableName": table_name, "Key": {"id": mock_name}, "ConsistentRead": True}
    stubber.add_response("get_item", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name, ConsistentRead=True)

        assert value == mock_value
        # confirm table resource client comes from the same custom client provided
        assert id(table_resource_client.meta.client) == id(provider.table.meta.client)
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_dynamodb_provider_get_sdk_options_overwrite(mock_name, mock_value, config):
    """
    Test DynamoDBProvider.get() with SDK options that should be overwritten
    """

    table_name = "TEST_TABLE"

    # Create a new provider
    provider = parameters.DynamoDBProvider(table_name, boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.table.meta.client)
    response = {"Item": {"id": {"S": mock_name}, "value": {"S": mock_value}}}
    expected_params = {"TableName": table_name, "Key": {"id": mock_name}}
    stubber.add_response("get_item", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name, Key="THIS_SHOULD_BE_OVERWRITTEN")

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_dynamodb_provider_get_multiple(mock_name, mock_value, config):
    """
    Test DynamoDBProvider.get_multiple() with a non-cached path
    """

    mock_param_names = ["A", "B", "C"]
    table_name = "TEST_TABLE"

    # Create a new provider
    provider = parameters.DynamoDBProvider(table_name, boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.table.meta.client)
    response = {
        "Items": [
            {"id": {"S": mock_name}, "sk": {"S": name}, "value": {"S": f"{mock_value}/{name}"}}
            for name in mock_param_names
        ],
    }
    expected_params = {"TableName": table_name, "KeyConditionExpression": Key("id").eq(mock_name)}
    stubber.add_response("query", response, expected_params)
    stubber.activate()

    try:
        values = provider.get_multiple(mock_name)

        stubber.assert_no_pending_responses()

        assert len(values) == len(mock_param_names)
        for name in mock_param_names:
            assert name in values
            assert values[name] == f"{mock_value}/{name}"
    finally:
        stubber.deactivate()


@pytest.mark.parametrize("sort_attr", ["sk", "custom_sort_key"])
def test_dynamodb_provider_get_multiple_missing_sort_attribute(mock_name, config, sort_attr):
    table_name = "TEST_TABLE"
    provider = parameters.DynamoDBProvider(table_name, sort_attr=sort_attr, boto_config=config)
    response = {"Items": [{"id": {"S": mock_name}, "value": {"S": "value"}}]}
    expected_params = {"TableName": table_name, "KeyConditionExpression": Key("id").eq(mock_name)}

    with stub.Stubber(provider.table.meta.client) as stubber:
        stubber.add_response("query", response, expected_params)

        with pytest.raises(parameters.GetParameterError) as exc_info:
            provider.get_multiple(mock_name)

        assert str(exc_info.value) == (
            f"Sort attribute '{sort_attr}' missing from an item for parameter '{mock_name}' in table '{table_name}'"
        )
        stubber.assert_no_pending_responses()


def test_dynamodb_provider_get_multiple_auto(mock_name, mock_value, config):
    """
    Test DynamoDBProvider.get_multiple() with transform = "auto"
    """
    mock_binary = mock_value.encode()
    mock_binary_data = base64.b64encode(mock_binary).decode()
    mock_json_data = json.dumps({mock_name: mock_value})
    mock_params = {"D.json": mock_json_data, "E.binary": mock_binary_data, "F": mock_value}
    table_name = "TEST_TABLE_AUTO"

    # Create a new provider
    provider = parameters.DynamoDBProvider(table_name, boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.table.meta.client)
    response = {
        "Items": [
            {"id": {"S": mock_name}, "sk": {"S": name}, "value": {"S": value}} for (name, value) in mock_params.items()
        ],
    }
    expected_params = {"TableName": table_name, "KeyConditionExpression": Key("id").eq(mock_name)}
    stubber.add_response("query", response, expected_params)
    stubber.activate()

    try:
        values = provider.get_multiple(mock_name, transform="auto")

        stubber.assert_no_pending_responses()

        assert len(values) == len(mock_params)
        for key in mock_params.keys():
            assert key in values
            if key.endswith(".json"):
                assert values[key][mock_name] == mock_value
            elif key.endswith(".binary"):
                assert values[key] == mock_binary
            else:
                assert values[key] == mock_value
    finally:
        stubber.deactivate()


def test_dynamodb_provider_get_multiple_next_token(mock_name, mock_value, config):
    """
    Test DynamoDBProvider.get_multiple() with a non-cached path
    """

    mock_param_names = ["A", "B", "C"]
    table_name = "TEST_TABLE"

    # Create a new provider
    provider = parameters.DynamoDBProvider(table_name, boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.table.meta.client)

    # First call
    response = {
        "Items": [
            {"id": {"S": mock_name}, "sk": {"S": name}, "value": {"S": f"{mock_value}/{name}"}}
            for name in mock_param_names[:1]
        ],
        "LastEvaluatedKey": {"id": {"S": mock_name}, "sk": {"S": mock_param_names[0]}},
    }
    expected_params = {"TableName": table_name, "KeyConditionExpression": Key("id").eq(mock_name)}
    stubber.add_response("query", response, expected_params)

    # Second call
    response = {
        "Items": [
            {"id": {"S": mock_name}, "sk": {"S": name}, "value": {"S": f"{mock_value}/{name}"}}
            for name in mock_param_names[1:]
        ],
    }
    expected_params = {
        "TableName": table_name,
        "KeyConditionExpression": Key("id").eq(mock_name),
        "ExclusiveStartKey": {"id": mock_name, "sk": mock_param_names[0]},
    }
    stubber.add_response("query", response, expected_params)
    stubber.activate()

    try:
        values = provider.get_multiple(mock_name)

        stubber.assert_no_pending_responses()

        assert len(values) == len(mock_param_names)
        for name in mock_param_names:
            assert name in values
            assert values[name] == f"{mock_value}/{name}"
    finally:
        stubber.deactivate()


def test_dynamodb_provider_get_multiple_sdk_options(mock_name, mock_value, config):
    """
    Test DynamoDBProvider.get_multiple() with custom SDK options
    """

    mock_param_names = ["A", "B", "C"]
    table_name = "TEST_TABLE"

    # Create a new provider
    provider = parameters.DynamoDBProvider(table_name, boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.table.meta.client)
    response = {
        "Items": [
            {"id": {"S": mock_name}, "sk": {"S": name}, "value": {"S": f"{mock_value}/{name}"}}
            for name in mock_param_names
        ],
    }
    expected_params = {
        "TableName": table_name,
        "KeyConditionExpression": Key("id").eq(mock_name),
        "ConsistentRead": True,
    }
    stubber.add_response("query", response, expected_params)
    stubber.activate()

    try:
        values = provider.get_multiple(mock_name, ConsistentRead=True)

        stubber.assert_no_pending_responses()

        assert len(values) == len(mock_param_names)
        for name in mock_param_names:
            assert name in values
            assert values[name] == f"{mock_value}/{name}"
    finally:
        stubber.deactivate()


def test_dynamodb_provider_get_multiple_sdk_options_overwrite(mock_name, mock_value, config):
    """
    Test DynamoDBProvider.get_multiple() with custom SDK options that should be overwritten
    """

    mock_param_names = ["A", "B", "C"]
    table_name = "TEST_TABLE"

    # Create a new provider
    provider = parameters.DynamoDBProvider(table_name, boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.table.meta.client)
    response = {
        "Items": [
            {"id": {"S": mock_name}, "sk": {"S": name}, "value": {"S": f"{mock_value}/{name}"}}
            for name in mock_param_names
        ],
    }
    expected_params = {
        "TableName": table_name,
        "KeyConditionExpression": Key("id").eq(mock_name),
    }
    stubber.add_response("query", response, expected_params)
    stubber.activate()

    try:
        values = provider.get_multiple(mock_name, KeyConditionExpression="THIS_SHOULD_BE_OVERWRITTEN")

        stubber.assert_no_pending_responses()

        assert len(values) == len(mock_param_names)
        for name in mock_param_names:
            assert name in values
            assert values[name] == f"{mock_value}/{name}"
    finally:
        stubber.deactivate()


def test_ssm_provider_get(mock_name, mock_value, mock_version, config):
    """
    Test SSMProvider.get() with a non-cached value
    """

    # Create a new provider
    provider = parameters.SSMProvider(boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "Parameter": {
            "Name": mock_name,
            "Type": "String",
            "Value": mock_value,
            "Version": mock_version,
            "Selector": f"{mock_name}:{mock_version}",
            "SourceResult": "string",
            "LastModifiedDate": datetime(2015, 1, 1),
            "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{mock_name}",
        },
    }
    expected_params = {"Name": mock_name, "WithDecryption": False}
    stubber.add_response("get_parameter", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name)

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_get_with_invalid_max_age_env_var(mock_name, mock_value, mock_version, config, monkeypatch):
    """
    Test SSMProvider.get() when POWERTOOLS_PARAMETERS_MAX_AGE is empty or non-integer.

    A malformed environment variable must not break every parameters call: the
    documented default applies and a PowertoolsUserWarning names the ignored value.
    """

    # Create a new provider
    provider = parameters.SSMProvider(boto_config=config)

    # Stub the boto3 client; one SDK call per env var value tested
    stubber = stub.Stubber(provider.client)
    response = {
        "Parameter": {
            "Name": mock_name,
            "Type": "String",
            "Value": mock_value,
            "Version": mock_version,
            "Selector": f"{mock_name}:{mock_version}",
            "SourceResult": "string",
            "LastModifiedDate": datetime(2015, 1, 1),
            "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{mock_name}",
        },
    }
    expected_params = {"Name": mock_name, "WithDecryption": False}
    stubber.add_response("get_parameter", response, expected_params)
    stubber.add_response("get_parameter", response, expected_params)
    stubber.activate()

    try:
        for env_value in ("", "abc"):
            monkeypatch.setenv(constants.PARAMETERS_MAX_AGE_ENV, env_value)
            # Each iteration resolves the env var afresh: the default applied
            # after the first lookup would otherwise serve the second from cache.
            provider.clear_cache()
            with pytest.warns(PowertoolsUserWarning, match=constants.PARAMETERS_MAX_AGE_ENV):
                value = provider.get(mock_name)
            assert value == mock_value

        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_set_parameter(monkeypatch, mock_name, mock_value):
    """
    Test set_parameter()
    """

    class TestProvider(BaseProvider):
        def set(self, name: str, value: Any, *, overwrite: bool = False, **kwargs) -> str:
            assert name == mock_name
            return mock_value

        def _get(self, name: str, **kwargs) -> str:
            raise NotImplementedError()

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            raise NotImplementedError()

    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "ssm", TestProvider())

    value = parameters.set_parameter(name=mock_name, value=mock_value)

    assert value == mock_value


def test_ssm_provider_set_parameter(mock_name, mock_value, mock_version, config):
    """
    Test SSMProvider.set_parameter() with a non-cached value
    """
    # GIVEN a SSMProvider instance with default values
    provider = parameters.SSMProvider(boto_config=config)

    # WHEN setting a parameter
    stubber = stub.Stubber(provider.client)
    response = {"Version": mock_version, "Tier": "Standard"}
    expected_params = {
        "Name": mock_name,
        "Value": mock_value,
        "Type": "String",
        "Overwrite": False,
        "Description": "",
        "Tier": "Standard",
    }
    stubber.add_response("put_parameter", response, expected_params)
    stubber.activate()

    # THEN it should return values
    try:
        assert provider.set(name=mock_name, value=mock_value) == response
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_set_parameter_default_config(monkeypatch, mock_name, mock_value, mock_version):
    """
    Test SSMProvider._set() without specifying the config
    """
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-2")

    # GIVEN a SSMProvider instance with default values
    provider = parameters.SSMProvider()

    # WHEN setting a parameter
    stubber = stub.Stubber(provider.client)
    response = {"Version": mock_version, "Tier": "Advanced"}
    expected_params = {
        "Name": mock_name,
        "Value": mock_value,
        "Type": "String",
        "Overwrite": False,
        "Tier": "Standard",
        "Description": "",
    }
    stubber.add_response("put_parameter", response, expected_params)
    stubber.activate()

    # THEN it should return values
    try:
        assert provider.set(name=mock_name, value=mock_value) == response
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_set_parameter_with_custom_options(monkeypatch, mock_name, mock_value, mock_version):
    """
    Test SSMProvider._set() with custom options
    """

    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-2")

    # GIVEN a SSMProvider instance
    provider = parameters.SSMProvider()

    # WHEN using custom parameters
    stubber = stub.Stubber(provider.client)
    response = {"Version": mock_version, "Tier": "Advanced"}
    expected_params = {
        "Name": mock_name,
        "Value": mock_value,
        "Type": "SecureString",
        "Overwrite": True,
        "Tier": "Advanced",
        "Description": "Parameter",
        "KeyId": "validkmskey",
    }
    stubber.add_response("put_parameter", response, expected_params)
    stubber.activate()

    # THEN it should return values
    try:
        version = provider.set(
            name=mock_name,
            value=mock_value,
            tier="Advanced",
            parameter_type="SecureString",
            overwrite=True,
            description="Parameter",
            kms_key_id="validkmskey",
        )

        assert version == response
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_set_parameter_raise_on_failure(mock_name, mock_value, mock_version, config):
    """
    Test SSMProvider.set_parameter() with failure
    """
    # GIVEN a SSMProvider instance
    provider = parameters.SSMProvider(boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {"Version": mock_version, "Tier": "Standard"}
    expected_params = {
        "Name": mock_name,
        "Value": mock_value,
        "Type": "String",
        "Overwrite": False,
        "Description": "",
        "Tier": "NoTier",
    }
    stubber.add_response("put_parameter", response, expected_params)
    stubber.activate()

    # WHEN cannot set a Parameter with tier=NoTier
    # THEN raise SetParameterError
    with pytest.raises(parameters.exceptions.SetParameterError, match="Error setting parameter*"):
        try:
            provider.set(name=mock_name, value=mock_value)
            stubber.assert_no_pending_responses()
        finally:
            stubber.deactivate()


def test_ssm_provider_set_parameter_invalidates_cached_value(mock_name, mock_value, mock_version, config):
    """
    Test SSMProvider.set() removes a previously cached value so the next get returns the new one
    """
    # GIVEN a provider that has cached a parameter value
    provider = parameters.SSMProvider(boto_config=config)
    new_value = f"{mock_value}-new"

    stubber = stub.Stubber(provider.client)
    stubber.add_response(
        "get_parameter",
        {
            "Parameter": {
                "Name": mock_name,
                "Type": "String",
                "Value": mock_value,
                "Version": mock_version,
                "LastModifiedDate": datetime(2015, 1, 1),
                "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{mock_name}",
            },
        },
        {"Name": mock_name, "WithDecryption": False},
    )
    stubber.add_response(
        "put_parameter",
        {"Version": mock_version + 1, "Tier": "Standard"},
        {
            "Name": mock_name,
            "Value": new_value,
            "Type": "String",
            "Overwrite": True,
            "Description": "",
            "Tier": "Standard",
        },
    )
    stubber.add_response(
        "get_parameter",
        {
            "Parameter": {
                "Name": mock_name,
                "Type": "String",
                "Value": new_value,
                "Version": mock_version + 1,
                "LastModifiedDate": datetime(2015, 1, 1),
                "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{mock_name}",
            },
        },
        {"Name": mock_name, "WithDecryption": False},
    )
    stubber.activate()

    try:
        # WHEN reading the old value, writing a new one, and reading again
        assert provider.get(mock_name) == mock_value
        provider.set(name=mock_name, value=new_value, overwrite=True)

        # THEN the next read must hit SSM again and return the new value
        assert provider.get(mock_name) == new_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


@pytest.mark.parametrize("value", [["a.example.com", "b.example.com"], "a.example.com,b.example.com"])
def test_ssm_provider_set_parameter_string_list(mock_name, mock_version, config, value):
    """
    Test SSMProvider.set() with parameter_type="StringList" sends a comma separated string for a list or a string
    """
    # GIVEN a SSMProvider instance
    provider = parameters.SSMProvider(boto_config=config)

    # Stub the boto3 client, so botocore validates the request
    stubber = stub.Stubber(provider.client)
    response = {"Version": mock_version, "Tier": "Standard"}
    expected_params = {
        "Name": mock_name,
        "Value": "a.example.com,b.example.com",
        "Type": "StringList",
        "Overwrite": False,
        "Description": "",
        "Tier": "Standard",
    }
    stubber.add_response("put_parameter", response, expected_params)
    stubber.activate()

    try:
        # WHEN setting a StringList parameter
        result = provider.set(name=mock_name, value=value, parameter_type="StringList")

        # THEN SSM receives the items joined by commas
        assert result == response
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_set_parameter_string_list_item_with_comma(mock_name, config):
    """
    Test SSMProvider.set() with parameter_type="StringList" rejects a list item that contains a comma
    """
    # GIVEN a SSMProvider instance and no SSM call expected
    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.activate()

    try:
        # WHEN a list item contains a comma, which SSM would read as two items
        # THEN raise SetParameterError before calling SSM
        with pytest.raises(parameters.exceptions.SetParameterError, match="cannot contain a comma"):
            provider.set(name=mock_name, value=["a,b", "c"], parameter_type="StringList")
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_set_parameter_invalidates_only_exact_name(mock_name, mock_value, config):
    """
    Test SSMProvider.set() removes every cached transform of the exact name, preserving unrelated entries
    """
    # GIVEN a provider with cached values for every transform of the name, keys
    # carrying sdk_options, the two-element key used by get_parameters_by_name,
    # grouped entries, and a similarly prefixed parameter name
    provider = parameters.SSMProvider(boto_config=config)
    similar_name = f"{mock_name}-similar"

    transform_keys = [
        provider._build_cache_key(name=mock_name, transform=transform) for transform in (None, "json", "binary", "auto")
    ]
    sdk_option_keys = [
        provider._build_cache_key(name=mock_name, transform=transform, sdk_options={"decrypt": False})
        for transform in (None, "json")
    ]
    batch_key = (mock_name, None)
    single_value_keys = [*transform_keys, *sdk_option_keys, batch_key]
    grouped_key = provider._build_cache_key(name=mock_name, transform=None, is_nested=True)
    grouped_sdk_key = provider._build_cache_key(
        name=mock_name,
        transform=None,
        is_nested=True,
        sdk_options={"decrypt": False},
    )
    similar_key = provider._build_cache_key(name=similar_name)

    for key in single_value_keys:
        provider.add_to_cache(key=key, value=mock_value, max_age=60)
    provider.add_to_cache(key=grouped_key, value={similar_name: mock_value}, max_age=60)
    provider.add_to_cache(key=grouped_sdk_key, value={similar_name: mock_value}, max_age=60)
    provider.add_to_cache(key=similar_key, value=mock_value, max_age=60)

    stubber = stub.Stubber(provider.client)
    stubber.add_response(
        "put_parameter",
        {"Version": 2, "Tier": "Standard"},
        {
            "Name": mock_name,
            "Value": mock_value,
            "Type": "String",
            "Overwrite": True,
            "Description": "",
            "Tier": "Standard",
        },
    )
    stubber.activate()

    try:
        # WHEN setting the parameter
        provider.set(name=mock_name, value=mock_value, overwrite=True)

        # THEN every single-value entry for the exact name is removed
        assert all(key not in provider.store for key in single_value_keys)

        # AND grouped entries (with or without sdk_options) and similarly prefixed names are kept
        assert grouped_key in provider.store
        assert grouped_sdk_key in provider.store
        assert similar_key in provider.store
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_set_parameter_failure_keeps_cache(mock_name, mock_value, config):
    """
    Test SSMProvider.set() does not invalidate the cache when the write fails
    """
    # GIVEN a provider with a cached value
    provider = parameters.SSMProvider(boto_config=config)
    cache_key = provider._build_cache_key(name=mock_name)
    provider.add_to_cache(key=cache_key, value=mock_value, max_age=60)

    stubber = stub.Stubber(provider.client)
    stubber.add_client_error(
        "put_parameter",
        service_error_code="InternalServerError",
        service_message="Something went wrong",
        http_status_code=500,
    )
    stubber.activate()

    # WHEN the write fails
    try:
        with pytest.raises(parameters.exceptions.SetParameterError, match="Error setting parameter*"):
            provider.set(name=mock_name, value=mock_value, overwrite=True)
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()

    # THEN the cached value is kept
    assert provider.store[cache_key].value == mock_value


def test_ssm_provider_set_parameter_invalidates_get_parameters_by_name_cache(mock_name, mock_value, config):
    """
    Test SSMProvider.set() removes the two-element cache key used by get_parameters_by_name
    """
    # GIVEN a parameter cached through get_parameters_by_name
    provider = parameters.SSMProvider(boto_config=config)
    new_value = f"{mock_value}-new"
    parameters_batch = {mock_name: {}}

    stubber = stub.Stubber(provider.client)
    stubber.add_response(
        "get_parameters",
        build_get_parameters_stub(params={mock_name: mock_value}),
        {"Names": [mock_name]},
    )
    stubber.add_response(
        "put_parameter",
        {"Version": 2, "Tier": "Standard"},
        {
            "Name": mock_name,
            "Value": new_value,
            "Type": "String",
            "Overwrite": True,
            "Description": "",
            "Tier": "Standard",
        },
    )
    stubber.add_response(
        "get_parameters",
        build_get_parameters_stub(params={mock_name: new_value}),
        {"Names": [mock_name]},
    )
    stubber.activate()

    try:
        # WHEN reading the old value, writing a new one, and reading again
        assert provider.get_parameters_by_name(parameters=parameters_batch)[mock_name] == mock_value
        provider.set(name=mock_name, value=new_value, overwrite=True)

        # THEN the next batch read must hit SSM again and return the new value
        assert provider.get_parameters_by_name(parameters=parameters_batch)[mock_name] == new_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_set_secret(monkeypatch, mock_name, mock_value):
    """
    Test set_secret()
    """

    # GIVEN a mock implementation of BaseProvider set method
    class TestProvider(BaseProvider):
        def set(self, name: str, value: Any, *, overwrite: bool = False, **kwargs) -> str:
            assert name == mock_name
            return mock_value

        def _get(self, name: str, **kwargs) -> str:
            raise NotImplementedError()

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            raise NotImplementedError()

    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "secrets", TestProvider())

    # WHEN set_secret function is called
    value = parameters.set_secret(name=mock_name, value=mock_value)

    # THEN it should return the mock_value
    assert value == mock_value


def test_secret_provider_update_secret_with_plain_text_value(mock_name, mock_value, config):
    """
    Test SecretsProvider.set() with a plain text value
    """
    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    client_request_token = str(uuid.uuid4())

    # WHEN setting a secret with a plain text value
    stubber = stub.Stubber(provider.client)
    response = {"Name": mock_name, "ARN": f"arn:aws:secretsmanager:us-east-1:132456789012:secret/{mock_name}"}
    expected_params = {
        "SecretId": mock_name,
        "SecretString": mock_value,
        "ClientRequestToken": client_request_token,
    }
    stubber.add_response("put_secret_value", response, expected_params)
    stubber.activate()

    # THEN it should call put_secret_value with the plain text value and the client request token
    try:
        assert response == provider.set(name=mock_name, value=mock_value, client_request_token=client_request_token)
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secret_provider_update_secret_with_binary_value(mock_name, config):
    """
    Test SecretsProvider.set() with a binary value
    """

    mock_value = b"value_to_test"

    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # WHEN setting a secret with a binary value
    stubber = stub.Stubber(provider.client)
    response = {"Name": mock_name, "ARN": f"arn:aws:secretsmanager:us-east-1:132456789012:secret/{mock_name}"}
    expected_params = {
        "SecretId": mock_name,
        "SecretBinary": mock_value,
    }
    stubber.add_response("put_secret_value", response, expected_params)
    stubber.activate()

    # THEN it should call put_secret_value with the binary value
    try:
        assert response == provider.set(name=mock_name, value=mock_value)
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secret_provider_update_secret_with_dict_value(mock_name, config):
    """
    Test SecretsProvider.set() with a dict value
    """

    mock_value = {"key": "powertools"}

    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # WHEN setting a secret with a dictionary value
    stubber = stub.Stubber(provider.client)
    response = {"Name": mock_name, "ARN": f"arn:aws:secretsmanager:us-east-1:132456789012:secret/{mock_name}"}
    expected_params = {
        "SecretId": mock_name,
        "SecretString": json.dumps(mock_value),
    }
    stubber.add_response("put_secret_value", response, expected_params)
    stubber.activate()

    # THEN it should encode the dictionary as JSON and call put_secret_value with the encoded value
    try:
        assert response == provider.set(name=mock_name, value=mock_value)
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secret_provider_update_secret_with_raise_on_failure(mock_name, mock_value, config):
    """
    Test SecretsProvider.set() with raise on failure
    """
    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {"Name": mock_name, "ARN": f"arn:aws:secretsmanager:us-east-1:132456789012:secret/{mock_name}"}
    expected_params = {
        "SecretName": mock_name,
        "SecretString": mock_value,
    }
    stubber.add_response("put_secret_value", response, expected_params)
    stubber.activate()

    # WHEN cannot update a Secret with wrong parameter
    # THEN raise SetSecretError
    with pytest.raises(parameters.exceptions.SetSecretError, match="Error setting secret*"):
        try:
            assert response == provider.set(name=mock_name, value=mock_value)
            stubber.assert_no_pending_responses()
        finally:
            stubber.deactivate()


def test_secret_provider_create_secret(mocker, mock_name, mock_value, config):
    """
    Test Test SecretsProvider.set() forcing a new secret creation
    """
    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # WHEN the put_secret_value method raises a ResourceNotFoundException
    mock_update_secret = mocker.patch.object(provider, "_update_secret")
    mock_update_secret.side_effect = provider.client.exceptions.ResourceNotFoundException(
        {"Error": {"Code": "ResourceNotFoundException"}},
        "put_secret_value",
    )

    # WHEN setting values for a new secret
    client_request_token = str(uuid.uuid4())
    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {"Name": mock_name, "ARN": f"arn:aws:secretsmanager:us-east-1:132456789012:secret/{mock_name}"}
    expected_params = {
        "Name": mock_name,
        "SecretString": mock_value,
        "ClientRequestToken": client_request_token,
    }

    # THEN it should call create_secret
    stubber.add_response("create_secret", response, expected_params)
    stubber.activate()

    try:
        assert response == provider.set(name=mock_name, value=mock_value, client_request_token=client_request_token)
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secret_provider_create_secret_raise_on_error(mocker, mock_name, mock_value, config):
    """
    Test Test SecretsProvider.set() forcing a new secret creation
    """
    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # WHEN the put_secret_value method raises a ResourceNotFoundException
    mock_update_secret = mocker.patch.object(provider, "_update_secret")
    mock_update_secret.side_effect = provider.client.exceptions.ResourceNotFoundException(
        {"Error": {"Code": "ResourceNotFoundException"}},
        "put_secret_value",
    )

    # WHEN setting values for a new secret with wrong parameters
    client_request_token = str(uuid.uuid4())
    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {"Name": mock_name, "ARN": f"arn:aws:secretsmanager:us-east-1:132456789012:secret/{mock_name}"}
    expected_params = {
        "NameSecret": mock_name,
        "SecretString": mock_value,
        "ClientRequestToken": client_request_token,
    }
    stubber.add_response("create_secret", response, expected_params)
    stubber.activate()

    # WHEN cannot update a Secret with wrong parameter
    # THEN raise SetSecretError
    with pytest.raises(parameters.exceptions.SetSecretError, match="Error setting secret*"):
        try:
            assert response == provider.set(name=mock_name, value=mock_value)
            stubber.assert_no_pending_responses()
        finally:
            stubber.deactivate()


def test_secret_provider_update_secret_invalidates_cached_value(mock_name, mock_value, config):
    """
    Test SecretsProvider.set() removes a previously cached value when updating a secret
    """
    # GIVEN a provider that has cached a secret value
    provider = parameters.SecretsProvider(boto_config=config)
    new_value = f"{mock_value}-new"
    secret_arn = f"arn:aws:secretsmanager:us-east-1:132456789012:secret/{mock_name}"

    stubber = stub.Stubber(provider.client)
    stubber.add_response(
        "get_secret_value",
        {"ARN": secret_arn, "Name": mock_name, "SecretString": mock_value},
        {"SecretId": mock_name},
    )
    stubber.add_response(
        "put_secret_value",
        {"ARN": secret_arn, "Name": mock_name},
        {"SecretId": mock_name, "SecretString": new_value},
    )
    stubber.add_response(
        "get_secret_value",
        {"ARN": secret_arn, "Name": mock_name, "SecretString": new_value},
        {"SecretId": mock_name},
    )
    stubber.activate()

    try:
        # WHEN reading the old value, writing a new one, and reading again
        assert provider.get(mock_name) == mock_value
        provider.set(name=mock_name, value=new_value)

        # THEN the next read must hit Secrets Manager again and return the new value
        assert provider.get(mock_name) == new_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secret_provider_create_secret_invalidates_cached_value(mocker, mock_name, mock_value, config):
    """
    Test SecretsProvider.set() removes a previously cached value when creating a secret
    """
    # GIVEN a provider that has cached a secret value
    provider = parameters.SecretsProvider(boto_config=config)
    new_value = f"{mock_value}-new"
    secret_arn = f"arn:aws:secretsmanager:us-east-1:132456789012:secret/{mock_name}"

    stubber = stub.Stubber(provider.client)
    stubber.add_response(
        "get_secret_value",
        {"ARN": secret_arn, "Name": mock_name, "SecretString": mock_value},
        {"SecretId": mock_name},
    )
    stubber.add_response(
        "create_secret",
        {"ARN": secret_arn, "Name": mock_name},
        {"Name": mock_name, "SecretString": new_value},
    )
    stubber.add_response(
        "get_secret_value",
        {"ARN": secret_arn, "Name": mock_name, "SecretString": new_value},
        {"SecretId": mock_name},
    )
    stubber.activate()

    try:
        # GIVEN a cached value for the secret
        assert provider.get(mock_name) == mock_value

        # WHEN the secret doesn't exist yet and must be created
        mock_update_secret = mocker.patch.object(provider, "_update_secret")
        mock_update_secret.side_effect = provider.client.exceptions.ResourceNotFoundException(
            {"Error": {"Code": "ResourceNotFoundException"}},
            "put_secret_value",
        )

        provider.set(name=mock_name, value=new_value)

        # THEN the next read must hit Secrets Manager again and return the new value
        assert provider.get(mock_name) == new_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secret_provider_set_failure_keeps_cache(mock_name, mock_value, config):
    """
    Test SecretsProvider.set() does not invalidate the cache when the write fails
    """
    # GIVEN a provider with a cached value
    provider = parameters.SecretsProvider(boto_config=config)
    cache_key = provider._build_cache_key(name=mock_name)
    provider.add_to_cache(key=cache_key, value=mock_value, max_age=60)

    stubber = stub.Stubber(provider.client)
    stubber.add_client_error(
        "put_secret_value",
        service_error_code="InternalServiceError",
        service_message="Something went wrong",
        http_status_code=500,
    )
    stubber.activate()

    # WHEN the write fails
    try:
        with pytest.raises(parameters.exceptions.SetSecretError, match="Error setting secret*"):
            provider.set(name=mock_name, value=mock_value)
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()

    # THEN the cached value is kept
    assert provider.store[cache_key].value == mock_value


def test_ssm_provider_get_with_custom_client(mock_name, mock_value, mock_version, config):
    """
    Test SSMProvider.get() with a non-cached value
    """

    client = boto3.client("ssm", config=config)

    # Create a new provider
    provider = parameters.SSMProvider(boto3_client=client)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "Parameter": {
            "Name": mock_name,
            "Type": "String",
            "Value": mock_value,
            "Version": mock_version,
            "Selector": f"{mock_name}:{mock_version}",
            "SourceResult": "string",
            "LastModifiedDate": datetime(2015, 1, 1),
            "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{mock_name}",
        },
    }
    expected_params = {"Name": mock_name, "WithDecryption": False}
    stubber.add_response("get_parameter", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name)

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_get_with_decrypt_environment_variable(monkeypatch, mock_name, mock_value, mock_version, config):
    """
    Test SSMProvider.get() with decrypt value replaced by environment variable
    """

    # Setting environment variable to override the default value
    monkeypatch.setenv("POWERTOOLS_PARAMETERS_SSM_DECRYPT", "true")

    # Create a new provider
    provider = parameters.SSMProvider(boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "Parameter": {
            "Name": mock_name,
            "Type": "String",
            "Value": mock_value,
            "Version": mock_version,
            "Selector": f"{mock_name}:{mock_version}",
            "SourceResult": "string",
            "LastModifiedDate": datetime(2015, 1, 1),
            "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{mock_name}",
        },
    }
    expected_params = {"Name": mock_name, "WithDecryption": True}
    stubber.add_response("get_parameter", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name)

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_get_default_config(monkeypatch, mock_name, mock_value, mock_version):
    """
    Test SSMProvider.get() without specifying the config
    """

    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")

    # Create a new provider
    provider = parameters.SSMProvider()

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "Parameter": {
            "Name": mock_name,
            "Type": "String",
            "Value": mock_value,
            "Version": mock_version,
            "Selector": f"{mock_name}:{mock_version}",
            "SourceResult": "string",
            "LastModifiedDate": datetime(2015, 1, 1),
            "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{mock_name}",
        },
    }
    expected_params = {"Name": mock_name, "WithDecryption": False}
    stubber.add_response("get_parameter", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name)

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_get_cached(mock_name, mock_value, config):
    """
    Test SSMProvider.get() with a cached value
    """

    # Create a new provider
    provider = parameters.SSMProvider(boto_config=config)

    # Inject value in the internal store
    # SSMProvider.get() always passes decrypt to the SDK call, so it is part of the key
    cache_key = provider._build_cache_key(name=mock_name, sdk_options={"decrypt": False})
    provider.add_to_cache(key=cache_key, value=mock_value, max_age=60)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    stubber.activate()

    try:
        value = provider.get(mock_name)

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_providers_global_clear_cache(mock_name, mock_value, monkeypatch):
    # GIVEN all providers are previously initialized
    # and parameters, secrets, and app config are fetched
    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            return mock_value

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]: ...

    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "ssm", TestProvider())
    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "secrets", TestProvider())
    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "appconfig:test:test", TestProvider())

    parameters.get_parameter(mock_name)
    parameters.get_secret(mock_name)
    parameters.get_app_config(name=mock_name, environment="test", application="test")

    # WHEN clear_caches is called
    parameters.clear_caches()

    # THEN all providers cache should be reset
    assert parameters.base.DEFAULT_PROVIDERS == {}


def test_ssm_provider_clear_cache(mock_name, mock_value, config):
    # GIVEN a provider is initialized with a cached value
    provider = parameters.SSMProvider(boto_config=config)
    provider.store[(mock_name, None)] = ExpirableValue(mock_value, datetime.now() + timedelta(seconds=60))

    # WHEN clear_cache is called from within the provider instance
    provider.clear_cache()

    # THEN store should be empty
    assert provider.store == {}


def test_ssm_provider_get_parameters_by_name_raise_on_failure(mock_name, mock_value, config):
    # GIVEN two parameters are requested
    provider = parameters.SSMProvider(boto_config=config)
    success = f"/dev/{mock_name}"
    fail = f"/prod/{mock_name}"

    params = {success: {}, fail: {}}
    param_names = list(params.keys())
    stub_params = {success: mock_value}

    expected_stub_response = build_get_parameters_stub(params=stub_params, invalid_parameters=[fail])
    expected_stub_params = {"Names": param_names}

    stubber = stub.Stubber(provider.client)
    stubber.add_response("get_parameters", expected_stub_response, expected_stub_params)
    stubber.activate()

    # WHEN one of them fails to be retrieved
    # THEN raise GetParameterError
    with pytest.raises(parameters.exceptions.GetParameterError, match=f"Failed to fetch parameters: .*{fail}.*"):
        try:
            provider.get_parameters_by_name(parameters=params)
            stubber.assert_no_pending_responses()
        finally:
            stubber.deactivate()


def test_ssm_provider_get_parameters_by_name_raise_on_get_parameters_error(mock_name, config):
    # GIVEN two parameters are requested
    provider = parameters.SSMProvider(boto_config=config)
    params = {f"/dev/{mock_name}": {}, f"/prod/{mock_name}": {}}
    param_names = list(params.keys())

    expected_stub_params = {"Names": param_names}

    stubber = stub.Stubber(provider.client)
    stubber.add_client_error("get_parameters", "InvalidKeyId", expected_params=expected_stub_params)
    stubber.activate()

    # WHEN the GetParameters call itself fails
    # THEN raise GetParameterError instead of returning an empty dict
    with pytest.raises(parameters.exceptions.GetParameterError, match="Failed to fetch parameters"):
        try:
            provider.get_parameters_by_name(parameters=params, raise_on_error=True)
            stubber.assert_no_pending_responses()
        finally:
            stubber.deactivate()


def test_ssm_provider_get_parameters_by_name_raise_on_get_parameters_error_decrypt(mock_name, config):
    # GIVEN two parameters are requested, all with decrypt enabled (GetParameters WithDecryption batch)
    provider = parameters.SSMProvider(boto_config=config)
    params = {f"/dev/{mock_name}": {"decrypt": True}, f"/prod/{mock_name}": {"decrypt": True}}
    param_names = list(params.keys())

    expected_stub_params = {"Names": param_names, "WithDecryption": True}

    stubber = stub.Stubber(provider.client)
    stubber.add_client_error("get_parameters", "InternalServerError", expected_params=expected_stub_params)
    stubber.activate()

    # WHEN the GetParameters call itself fails
    # THEN raise GetParameterError instead of returning an empty dict
    with pytest.raises(parameters.exceptions.GetParameterError, match="Failed to fetch parameters"):
        try:
            provider.get_parameters_by_name(parameters=params, raise_on_error=True)
            stubber.assert_no_pending_responses()
        finally:
            stubber.deactivate()


def test_ssm_provider_get_parameters_by_name_do_not_raise_on_failure(mock_name, mock_value, config):
    # GIVEN two parameters are requested
    success = f"/dev/{mock_name}"
    fail = f"/prod/{mock_name}"
    params = {success: {}, fail: {}}
    param_names = list(params.keys())
    stub_params = {success: mock_value}

    expected_stub_response = build_get_parameters_stub(params=stub_params, invalid_parameters=[fail])
    expected_stub_params = {"Names": param_names}

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.add_response("get_parameters", expected_stub_response, expected_stub_params)
    stubber.activate()

    # WHEN one of them fails to be retrieved
    try:
        ret = provider.get_parameters_by_name(parameters=params, raise_on_error=False)

        # THEN there should be no error raised
        # and failed ones available within "_errors" key
        stubber.assert_no_pending_responses()
        assert ret["_errors"]
        assert len(ret["_errors"]) == 1
        assert fail not in ret
    finally:
        stubber.deactivate()


def test_ssm_provider_get_parameters_by_name_do_not_raise_on_failure_transform(mock_name, mock_value, config):
    success = f"/dev/{mock_name}"
    fail = f"/prod/{mock_name}"
    params = {success: {}, fail: {}}
    param_names = list(params.keys())
    expected_value = {"value": mock_value}
    stub_params = {success: json.dumps(expected_value)}

    expected_stub_response = build_get_parameters_stub(params=stub_params, invalid_parameters=[fail])
    expected_stub_params = {"Names": param_names}

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.add_response("get_parameters", expected_stub_response, expected_stub_params)
    stubber.activate()

    try:
        ret = provider.get_parameters_by_name(parameters=params, transform="json", raise_on_error=False)

        stubber.assert_no_pending_responses()
        assert ret[success] == expected_value
        assert ret["_errors"]
        assert len(ret["_errors"]) == 1
        assert fail not in ret
    finally:
        stubber.deactivate()


def test_ssm_provider_get_parameters_by_name_do_not_raise_on_transform_failure_with_decrypt(mock_name):
    # GIVEN one parameter needs decryption and its value can't be transformed
    # and a second parameter is successfully fetched through the batch API
    decrypt_fail = f"/decrypt/{mock_name}"
    success = f"/batch/{mock_name}"
    params = {decrypt_fail: {"decrypt": True}, success: {}}
    expected_value = {"value": "success"}

    class FakeClient:
        def get_parameter(self, **kwargs):
            assert kwargs["Name"] == decrypt_fail
            assert kwargs["WithDecryption"] is True
            return {"Parameter": {"Name": decrypt_fail, "Value": "not json", "Type": "String", "Version": 1}}

        def get_parameters(self, **kwargs):
            assert kwargs["Names"] == [success]
            return build_get_parameters_stub(params={success: json.dumps(expected_value)})

    provider = parameters.SSMProvider(boto3_client=FakeClient())

    # WHEN fail-fast is disabled in get_parameters_by_name
    ret = provider.get_parameters_by_name(parameters=params, transform="json", raise_on_error=False)

    # THEN no error is raised, the transform failure is reported under "_errors",
    # and its value is not returned
    assert ret[success] == expected_value
    assert ret["_errors"] == [decrypt_fail]
    assert decrypt_fail not in ret


def test_ssm_provider_get_parameters_by_name_do_not_cache_failed_transform(mock_name):
    # GIVEN a parameter whose value can't be transformed
    param = f"/{mock_name}"
    params = {param: {}}
    corrected_value = {"value": "corrected"}

    class FakeClient:
        def __init__(self):
            self.get_parameters_calls = 0

        def get_parameters(self, **kwargs):
            self.get_parameters_calls += 1
            assert kwargs["Names"] == [param]

            if self.get_parameters_calls == 1:
                return build_get_parameters_stub(params={param: "not json"})

            return build_get_parameters_stub(params={param: json.dumps(corrected_value)})

    client = FakeClient()
    provider = parameters.SSMProvider(boto3_client=client)

    # WHEN fail-fast is disabled in get_parameters_by_name
    ret = provider.get_parameters_by_name(parameters=params, transform="json", raise_on_error=False)

    # THEN the transform failure is reported and not cached
    assert ret["_errors"] == [param]
    assert param not in ret
    assert provider._build_cache_key(name=param, transform="json", sdk_options={"decrypt": False}) not in provider.store

    # WHEN fetching again after the parameter is corrected
    ret = provider.get_parameters_by_name(parameters=params, transform="json", raise_on_error=False)

    # THEN a fresh request is made and the corrected value is returned instead of a cached failure
    assert client.get_parameters_calls == 2
    assert ret["_errors"] == []
    assert ret[param] == corrected_value
    assert provider._build_cache_key(name=param, transform="json", sdk_options={"decrypt": False}) in provider.store


def test_ssm_provider_get_parameters_by_name_raise_on_transform_failure_with_decrypt(mock_name, config):
    # GIVEN one parameter needs decryption and its value can't be transformed
    decrypt_fail = f"/decrypt/{mock_name}"
    success = f"/batch/{mock_name}"
    params = {decrypt_fail: {"decrypt": True}, success: {}}

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.add_response(
        "get_parameter",
        {"Parameter": {"Name": decrypt_fail, "Value": "not json", "Type": "String", "Version": 1}},
        {"Name": decrypt_fail, "WithDecryption": True},
    )
    stubber.activate()

    # WHEN using get_parameters_by_name with fail-fast enabled (default)
    try:
        with pytest.raises(parameters.TransformParameterError):
            provider.get_parameters_by_name(parameters=params, transform="json")

        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_get_parameters_by_name_raise_on_batch_transform_failure(mock_name):
    # GIVEN a batch parameter whose value can't be transformed
    param = f"/{mock_name}"
    params = {param: {}}

    class FakeClient:
        def get_parameters(self, **kwargs):
            assert kwargs["Names"] == [param]
            return build_get_parameters_stub(params={param: "not json"})

    provider = parameters.SSMProvider(boto3_client=FakeClient())

    # WHEN using get_parameters_by_name with fail-fast enabled (default)
    with pytest.raises(parameters.TransformParameterError):
        provider.get_parameters_by_name(parameters=params, transform="json")


def test_ssm_provider_get_parameters_by_name_json_null_is_not_a_transform_failure(mock_name):
    # GIVEN parameters whose values are valid JSON null
    decrypt_param = f"/decrypt/{mock_name}"
    batch_param = f"/batch/{mock_name}"
    params = {decrypt_param: {"decrypt": True}, batch_param: {}}

    class FakeClient:
        def get_parameter(self, **kwargs):
            assert kwargs["Name"] == decrypt_param
            assert kwargs["WithDecryption"] is True
            return {"Parameter": {"Name": decrypt_param, "Value": "null", "Type": "String", "Version": 1}}

        def get_parameters(self, **kwargs):
            assert kwargs["Names"] == [batch_param]
            return build_get_parameters_stub(params={batch_param: "null"})

    provider = parameters.SSMProvider(boto3_client=FakeClient())

    # WHEN fail-fast is disabled in get_parameters_by_name
    ret = provider.get_parameters_by_name(parameters=params, transform="json", raise_on_error=False)

    # THEN JSON null is a successful transform, not reported as a failure
    assert ret["_errors"] == []
    assert ret[decrypt_param] is None
    assert ret[batch_param] is None
    assert (
        provider._build_cache_key(name=batch_param, transform="json", sdk_options={"decrypt": False}) in provider.store
    )


def test_ssm_provider_get_parameters_by_name_auto_transform_infers_from_parameter_name(mock_name, mock_value, config):
    # GIVEN transform="auto" and a parameter name suffixed with ".json"
    # (auto-transform must infer the transform method from the parameter name, not its value)
    success = f"/dev/{mock_name}.json"
    fail = "/does_not_exist"  # stub model doesn't support all-success yet
    params = {success: {}, fail: {}}
    param_names = list(params.keys())
    expected_value = {"value": mock_value}
    stub_params = {success: json.dumps(expected_value)}

    expected_stub_response = build_get_parameters_stub(params=stub_params, invalid_parameters=[fail])
    expected_stub_params = {"Names": param_names}

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.add_response("get_parameters", expected_stub_response, expected_stub_params)
    stubber.activate()

    try:
        ret = provider.get_parameters_by_name(parameters=params, transform="auto", raise_on_error=False)

        stubber.assert_no_pending_responses()
        # THEN the value should be parsed as JSON, not returned as a raw string
        assert ret[success] == expected_value
    finally:
        stubber.deactivate()


def test_ssm_provider_get_parameters_by_name_do_not_raise_on_failure_with_decrypt(mock_name, config):
    # GIVEN one parameter requires decryption and an arbitrary SDK error occurs
    param = f"/{mock_name}"
    params = {param: {"decrypt": True}}

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.add_client_error("get_parameters", "InvalidKeyId")
    stubber.activate()

    # WHEN fail-fast is disabled in get_parameters_by_name
    try:
        ret = provider.get_parameters_by_name(parameters=params, raise_on_error=False)
        stubber.assert_no_pending_responses()

        # THEN there should be no error raised but added under `_errors` key
        assert ret["_errors"]
        assert len(ret["_errors"]) == 1
        assert param not in ret
    finally:
        stubber.deactivate()


@pytest.mark.parametrize("decrypt", [False, True])
@pytest.mark.parametrize("error_code", ["ThrottlingException", "InvalidKeyId", "InternalServerError"])
def test_ssm_provider_get_parameters_by_name_wraps_client_error(mock_name, config, error_code, decrypt):
    # GIVEN the GetParameters call fails with an SDK error
    param = f"/{mock_name}"
    expected_params = {"Names": [param], "WithDecryption": True} if decrypt else {"Names": [param]}

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.add_client_error("get_parameters", error_code, expected_params=expected_params)
    stubber.activate()

    # WHEN fail-fast is enabled in get_parameters_by_name
    # THEN the SDK error should be wrapped in GetParameterError
    try:
        with pytest.raises(parameters.exceptions.GetParameterError, match=error_code):
            provider.get_parameters_by_name(parameters={param: {}}, decrypt=decrypt)
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_get_parameters_by_name_do_not_raise_on_client_error(mock_name, mock_value, config):
    # GIVEN 11 parameters, fetched in two GetParameters chunks
    # the first chunk has one invalid parameter and the second chunk is throttled
    names = [f"/{mock_name}/{i}" for i in range(11)]
    first_chunk = dict.fromkeys(names[:10], mock_value)
    invalid, throttled = names[9], names[10]

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.add_response(
        "get_parameters",
        build_get_parameters_stub(params=first_chunk, invalid_parameters=[invalid]),
        {"Names": names[:10]},
    )
    stubber.add_client_error("get_parameters", "ThrottlingException", expected_params={"Names": [throttled]})
    stubber.activate()

    # WHEN fail-fast is disabled in get_parameters_by_name
    try:
        ret = provider.get_parameters_by_name(parameters={name: {} for name in names}, raise_on_error=False)
        stubber.assert_no_pending_responses()

        # THEN both failures should be reported under `_errors` key and the successful values kept
        assert ret["_errors"] == [invalid, throttled]
        assert all(ret[name] == mock_value for name in names[:9])
    finally:
        stubber.deactivate()


def test_ssm_provider_get_parameters_by_name_do_not_raise_on_failure_batch_decrypt_combined(
    mock_value,
    mock_version,
    config,
):
    # GIVEN three parameters are requested
    # one requires decryption, two can be batched
    # and an arbitrary SDK error is injected
    fail = "/fail"
    success = "/success"
    decrypt_fail = "/fail/decrypt"
    params = {decrypt_fail: {"decrypt": True}, success: {}, fail: {}}

    expected_stub_params = {"Names": [success, fail]}
    expected_stub_response = build_get_parameters_stub(
        params={fail: mock_value, success: mock_value},
        invalid_parameters=[fail],
    )

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.add_client_error("get_parameter")
    stubber.add_response("get_parameters", expected_stub_response, expected_stub_params)
    stubber.activate()

    # WHEN fail-fast is disabled in get_parameters_by_name
    # and only one parameter succeeds out of three
    try:
        ret = provider.get_parameters_by_name(parameters=params, raise_on_error=False)

        # THEN there should be no error raised
        # successful params returned accordingly
        # and failed ones available within "_errors" key
        stubber.assert_no_pending_responses()
        assert success in ret
        assert ret["_errors"]
        assert len(ret["_errors"]) == 2
        assert fail not in ret
        assert decrypt_fail not in ret
    finally:
        stubber.deactivate()


def test_ssm_provider_get_parameters_by_name_raise_on_reserved_errors_key(mock_name, mock_value, config):
    # GIVEN one of the parameters is named `_errors`
    success = f"/dev/{mock_name}"
    fail = "_errors"

    params = {success: {}, fail: {}}
    provider = parameters.SSMProvider(boto_config=config)

    # WHEN using get_parameters_by_name to fetch
    # THEN raise GetParameterError
    with pytest.raises(parameters.exceptions.GetParameterError, match="You cannot fetch a parameter named"):
        provider.get_parameters_by_name(parameters=params, raise_on_error=False)


def test_ssm_provider_get_parameters_by_name_all_decrypt_should_use_get_parameters_api(mock_name, mock_value, config):
    # GIVEN all parameters require decryption
    param_a = f"/a/{mock_name}"
    param_b = f"/b/{mock_name}"
    fail = "/does_not_exist"  # stub model doesn't support all-success yet

    all_params = {param_a: {}, param_b: {}, fail: {}}
    all_params_names = list(all_params.keys())

    expected_param_values = {param_a: mock_value, param_b: mock_value}
    expected_stub_response = build_get_parameters_stub(params=expected_param_values, invalid_parameters=[fail])
    expected_stub_params = {"Names": all_params_names, "WithDecryption": True}

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.add_response("get_parameters", expected_stub_response, expected_stub_params)
    stubber.activate()

    # WHEN get_parameters_by_name is called
    # THEN we should only use GetParameters WithDecryption=true to prevent throttling
    try:
        ret = provider.get_parameters_by_name(parameters=all_params, decrypt=True, raise_on_error=False)
        stubber.assert_no_pending_responses()

        assert ret is not None
    finally:
        stubber.deactivate()


def test_ssm_provider_get_parameters_by_name_does_not_mutate_input_and_honors_new_globals(
    mock_name,
    mock_value,
    config,
):
    # GIVEN a reusable parameters dict with a non-empty per-parameter override
    param = f"/a/{mock_name}"
    fail = "/does_not_exist"  # stub model doesn't support all-success yet
    all_params = {param: {"max_age": 0}, fail: {}}
    names = list(all_params.keys())
    stub_response = build_get_parameters_stub(params={param: mock_value}, invalid_parameters=[fail])

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    # first call: global decrypt defaults to False -> no WithDecryption
    stubber.add_response("get_parameters", stub_response, {"Names": names})
    # second call: new global decrypt=True must be honored
    stubber.add_response("get_parameters", stub_response, {"Names": names, "WithDecryption": True})
    stubber.activate()

    # WHEN get_parameters_by_name is called twice with different global options
    try:
        provider.get_parameters_by_name(parameters=all_params, raise_on_error=False)

        # THEN the caller's dict must not be modified
        assert all_params == {param: {"max_age": 0}, fail: {}}

        # AND a later global decrypt=True must not be overridden by stale values
        provider.get_parameters_by_name(parameters=all_params, decrypt=True, raise_on_error=False)
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def build_get_parameters_selector_stub(
    params: dict[str, Any],
    invalid_parameters: list[str],
) -> dict[str, list]:
    # SSM returns the bare name in "Name" and only the selector suffix (e.g. ":prod") in "Selector".
    # Names requested without a selector come back without "Selector".
    parameters_out = []
    for requested, value in params.items():
        name, sep, suffix = requested.partition(":")
        parameter = {
            "Name": name,
            "Type": "String",
            "Value": value,
            "Version": 3,
            "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{name.lstrip('/')}",
            "DataType": "text",
        }
        if sep:
            parameter["Selector"] = f":{suffix}"
        parameters_out.append(parameter)

    return {"Parameters": parameters_out, "InvalidParameters": invalid_parameters}


@pytest.mark.parametrize("decrypt", [False, True])
def test_ssm_provider_get_parameters_by_name_with_selector(mock_name, mock_value, config, decrypt):
    # GIVEN parameter names with a label and a version selector
    param_label = f"/a/{mock_name}:prod"
    param_version = f"/b/{mock_name}:3"
    fail = "/does_not_exist"  # stub model doesn't support all-success yet

    all_params = {param_label: {}, param_version: {}, fail: {}}
    expected_param_values = {param_label: mock_value, param_version: f"{mock_value}-v3"}
    expected_stub_response = build_get_parameters_selector_stub(params=expected_param_values, invalid_parameters=[fail])
    expected_stub_params: dict[str, Any] = {"Names": list(all_params.keys())}
    if decrypt:
        expected_stub_params["WithDecryption"] = True

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.add_response("get_parameters", expected_stub_response, expected_stub_params)
    stubber.activate()

    # WHEN get_parameters_by_name is called
    try:
        ret = provider.get_parameters_by_name(parameters=all_params, decrypt=decrypt, raise_on_error=False)
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()

    # THEN values should be keyed by the requested names, including the selector
    assert ret == {**expected_param_values, "_errors": [fail]}


def test_ssm_provider_get_parameters_by_name_with_selector_and_bare_name(mock_name, config):
    # GIVEN the same parameter requested by label, by version and without a selector
    param = f"/p/{mock_name}"
    fail = "/does_not_exist"  # stub model doesn't support all-success yet

    all_params = {f"{param}:prod": {}, f"{param}:1": {}, param: {}, fail: {}}
    expected_param_values = {f"{param}:prod": "label", f"{param}:1": "version-1", param: "latest"}
    expected_stub_response = build_get_parameters_selector_stub(params=expected_param_values, invalid_parameters=[fail])

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.add_response("get_parameters", expected_stub_response, {"Names": list(all_params.keys())})
    stubber.activate()

    # WHEN get_parameters_by_name is called
    try:
        ret = provider.get_parameters_by_name(parameters=all_params, raise_on_error=False)
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()

    # THEN each requested name keeps its own value, and the bare name gets the latest version
    assert ret == {**expected_param_values, "_errors": [fail]}


def test_ssm_provider_get_parameters_by_name_with_selector_cache(mock_name, mock_value, config):
    # GIVEN a parameter name with a label selector
    param_label = f"/a/{mock_name}:prod"
    fail = "/does_not_exist"  # stub model doesn't support all-success yet

    expected_stub_response = build_get_parameters_selector_stub(
        params={param_label: mock_value},
        invalid_parameters=[fail],
    )

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.add_response("get_parameters", expected_stub_response, {"Names": [param_label, fail]})
    stubber.activate()

    # WHEN get_parameters_by_name is called twice for the selector
    try:
        provider.get_parameters_by_name(parameters={param_label: {}, fail: {}}, raise_on_error=False)
        ret = provider.get_parameters_by_name(parameters={param_label: {}})
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()

    # THEN the second call should be served from the cache under the requested name
    assert ret == {param_label: mock_value}


def test_ssm_provider_get_parameters_by_name_with_arn(mock_value, config):
    # GIVEN a parameter requested by ARN, as required for parameters shared from another account.
    # SSM returns the bare name in "Name" and the requested ARN in "ARN".
    arn = "arn:aws:ssm:us-east-1:111111111111:parameter/shared/config"
    fail = "/does_not_exist"  # stub model doesn't support all-success yet
    stub_response = {
        "Parameters": [
            {
                "Name": "/shared/config",
                "Type": "String",
                "Value": mock_value,
                "Version": 1,
                "ARN": arn,
                "DataType": "text",
            },
        ],
        "InvalidParameters": [fail],
    }

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.add_response("get_parameters", stub_response, {"Names": [arn, fail]})
    stubber.activate()

    # WHEN get_parameters_by_name is called with the ARN, then again for the ARN alone
    try:
        ret = provider.get_parameters_by_name(parameters={arn: {}, fail: {}}, raise_on_error=False)
        cached = provider.get_parameters_by_name(parameters={arn: {}})
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()

    # THEN the value is keyed by the requested ARN, and the second call is served from cache
    assert ret == {arn: mock_value, "_errors": [fail]}
    assert cached == {arn: mock_value}


def test_dynamodb_provider_clear_cache(mock_name, mock_value, config):
    # GIVEN a provider is initialized with a cached value
    provider = parameters.DynamoDBProvider(table_name="test", boto_config=config)
    provider.store[(mock_name, None)] = ExpirableValue(mock_value, datetime.now() + timedelta(seconds=60))

    # WHEN clear_cache is called from within the provider instance
    provider.clear_cache()

    # THEN store should be empty
    assert provider.store == {}


def test_secrets_provider_clear_cache(mock_name, mock_value, config):
    # GIVEN a provider is initialized with a cached value
    provider = parameters.SecretsProvider(boto_config=config)
    provider.store[(mock_name, None)] = ExpirableValue(mock_value, datetime.now() + timedelta(seconds=60))

    # WHEN clear_cache is called from within the provider instance
    provider.clear_cache()

    # THEN store should be empty
    assert provider.store == {}


def test_appconf_provider_clear_cache(mock_name, config):
    # GIVEN a provider is initialized with a cached value
    provider = parameters.AppConfigProvider(environment="test", application="test", boto_config=config)
    provider.store[(mock_name, None)] = ExpirableValue(mock_value, datetime.now() + timedelta(seconds=60))

    # WHEN clear_cache is called from within the provider instance
    provider.clear_cache()

    # THEN store should be empty
    assert provider.store == {}


def _ssm_get_parameter_response(name: str, value: str, version: int) -> dict:
    return {
        "Parameter": {
            "Name": name,
            "Type": "SecureString",
            "Value": value,
            "Version": version,
            "Selector": f"{name}:{version}",
            "SourceResult": "string",
            "LastModifiedDate": datetime(2015, 1, 1),
            "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{name}",
        },
    }


def test_ssm_provider_get_decrypt_does_not_reuse_encrypted_cache(mock_name, mock_version, config):
    # GIVEN a parameter fetched without decryption and cached
    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.add_response(
        "get_parameter",
        _ssm_get_parameter_response(mock_name, "ciphertext", mock_version),
        {"Name": mock_name, "WithDecryption": False},
    )
    stubber.add_response(
        "get_parameter",
        _ssm_get_parameter_response(mock_name, "plaintext", mock_version),
        {"Name": mock_name, "WithDecryption": True},
    )
    stubber.activate()

    try:
        encrypted = provider.get(mock_name)

        # WHEN the same parameter is fetched with decrypt=True
        decrypted = provider.get(mock_name, decrypt=True)

        # THEN the second call reaches SSM instead of returning the cached ciphertext
        assert encrypted == "ciphertext"
        assert decrypted == "plaintext"
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_get_multiple_recursive_does_not_reuse_non_recursive_cache(mock_name, mock_version, config):
    # GIVEN a path fetched non-recursively and cached
    provider = parameters.SSMProvider(boto_config=config)

    def _response(names: list[str]) -> dict:
        return {
            "Parameters": [
                {
                    "Name": f"{mock_name}/{name}",
                    "Type": "String",
                    "Value": name,
                    "Version": mock_version,
                    "LastModifiedDate": datetime(2015, 1, 1),
                    "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{mock_name}/{name}",
                }
                for name in names
            ],
        }

    stubber = stub.Stubber(provider.client)
    stubber.add_response(
        "get_parameters_by_path",
        _response(["A"]),
        {"Path": mock_name, "Recursive": False, "WithDecryption": False},
    )
    stubber.add_response(
        "get_parameters_by_path",
        _response(["A", "B/C"]),
        {"Path": mock_name, "Recursive": True, "WithDecryption": False},
    )
    stubber.activate()

    try:
        shallow = provider.get_multiple(mock_name)

        # WHEN the same path is fetched recursively
        deep = provider.get_multiple(mock_name, recursive=True)

        # THEN the recursive call gets the nested parameter too
        assert shallow == {"A": "A"}
        assert deep == {"A": "A", "B/C": "B/C"}
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secrets_provider_get_different_sdk_options_are_cached_separately(mock_name, config):
    # GIVEN a secret fetched at one version stage and cached
    provider = parameters.SecretsProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.add_response(
        "get_secret_value",
        {"Name": mock_name, "SecretString": "previous-value"},
        {"SecretId": mock_name, "VersionStage": "AWSPREVIOUS"},
    )
    stubber.add_response(
        "get_secret_value",
        {"Name": mock_name, "SecretString": "current-value"},
        {"SecretId": mock_name, "VersionStage": "AWSCURRENT"},
    )
    stubber.activate()

    try:
        previous = provider.get(mock_name, VersionStage="AWSPREVIOUS")

        # WHEN it is fetched at another version stage, and again at the first one
        current = provider.get(mock_name, VersionStage="AWSCURRENT")
        previous_cached = provider.get(mock_name, VersionStage="AWSPREVIOUS")

        # THEN each stage has its own value and repeated calls are still served from the cache
        assert previous == "previous-value"
        assert current == "current-value"
        assert previous_cached == "previous-value"
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_base_provider_cache_key_includes_unhashable_sdk_options(mock_name):
    # GIVEN a provider whose SDK options hold an unhashable value
    calls: list[dict] = []

    class TestProvider(BaseProvider):
        def _get(self, name: str, **sdk_options) -> str:
            calls.append(sdk_options)
            return f"value-{len(calls)}"

        def _get_multiple(self, path: str, **sdk_options) -> dict[str, str]:
            raise NotImplementedError()

    provider = TestProvider()

    # WHEN the same name is fetched with different and then repeated options
    first = provider.get(mock_name, Filters=[{"Key": "a"}])
    second = provider.get(mock_name, Filters=[{"Key": "b"}])
    first_again = provider.get(mock_name, Filters=[{"Key": "a"}])

    # THEN only the distinct options reach the underlying store
    assert (first, second, first_again) == ("value-1", "value-2", "value-1")
    assert len(calls) == 2


def test_ssm_provider_get_expired(mock_name, mock_value, mock_version, config):
    """
    Test SSMProvider.get() with a cached but expired value
    """

    # Create a new provider
    provider = parameters.SSMProvider(boto_config=config)

    # Inject value in the internal store
    provider.store[(mock_name, None)] = ExpirableValue(mock_value, datetime.now() - timedelta(seconds=60))

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "Parameter": {
            "Name": mock_name,
            "Type": "String",
            "Value": mock_value,
            "Version": mock_version,
            "Selector": f"{mock_name}:{mock_version}",
            "SourceResult": "string",
            "LastModifiedDate": datetime(2015, 1, 1),
            "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{mock_name}",
        },
    }
    expected_params = {"Name": mock_name, "WithDecryption": False}
    stubber.add_response("get_parameter", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name)

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_get_sdk_options_overwrite(mock_name, mock_value, mock_version, config):
    """
    Test SSMProvider.get() with custom SDK options overwritten
    """

    # Create a new provider
    provider = parameters.SSMProvider(boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "Parameter": {
            "Name": mock_name,
            "Type": "String",
            "Value": mock_value,
            "Version": mock_version,
            "Selector": f"{mock_name}:{mock_version}",
            "SourceResult": "string",
            "LastModifiedDate": datetime(2015, 1, 1),
            "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{mock_name}",
        },
    }
    expected_params = {"Name": mock_name, "WithDecryption": False}
    stubber.add_response("get_parameter", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name, Name="THIS_SHOULD_BE_OVERWRITTEN", WithDecryption=True)

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_get_multiple_with_decrypt_environment_variable(
    monkeypatch,
    mock_name,
    mock_value,
    mock_version,
    config,
):
    """
    Test SSMProvider.get_multiple() with decrypt value replaced by environment variable
    """

    # Setting environment variable to override the default value
    monkeypatch.setenv("POWERTOOLS_PARAMETERS_SSM_DECRYPT", "true")

    mock_param_names = ["A", "B", "C"]

    # Create a new provider
    provider = parameters.SSMProvider(boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "Parameters": [
            {
                "Name": f"{mock_name}/{name}",
                "Type": "String",
                "Value": f"{mock_value}/{name}",
                "Version": mock_version,
                "Selector": f"{mock_name}/{name}:{mock_version}",
                "SourceResult": "string",
                "LastModifiedDate": datetime(2015, 1, 1),
                "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{mock_name}/{name}",
            }
            for name in mock_param_names
        ],
    }
    expected_params = {"Path": mock_name, "Recursive": False, "WithDecryption": True}
    stubber.add_response("get_parameters_by_path", response, expected_params)
    stubber.activate()

    try:
        values = provider.get_multiple(mock_name)

        stubber.assert_no_pending_responses()

        assert len(values) == len(mock_param_names)
        for name in mock_param_names:
            assert name in values
            assert values[name] == f"{mock_value}/{name}"
    finally:
        stubber.deactivate()


def test_ssm_provider_get_multiple(mock_name, mock_value, mock_version, config):
    """
    Test SSMProvider.get_multiple() with a non-cached path
    """

    mock_param_names = ["A", "B", "C"]

    # Create a new provider
    provider = parameters.SSMProvider(boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "Parameters": [
            {
                "Name": f"{mock_name}/{name}",
                "Type": "String",
                "Value": f"{mock_value}/{name}",
                "Version": mock_version,
                "Selector": f"{mock_name}/{name}:{mock_version}",
                "SourceResult": "string",
                "LastModifiedDate": datetime(2015, 1, 1),
                "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{mock_name}/{name}",
            }
            for name in mock_param_names
        ],
    }
    expected_params = {"Path": mock_name, "Recursive": False, "WithDecryption": False}
    stubber.add_response("get_parameters_by_path", response, expected_params)
    stubber.activate()

    try:
        values = provider.get_multiple(mock_name)

        stubber.assert_no_pending_responses()

        assert len(values) == len(mock_param_names)
        for name in mock_param_names:
            assert name in values
            assert values[name] == f"{mock_value}/{name}"
    finally:
        stubber.deactivate()


def test_ssm_provider_get_multiple_different_path(mock_name, mock_value, mock_version, config):
    """
    Test SSMProvider.get_multiple() with a non-cached path and names that don't start with the path
    """

    mock_param_names = ["A", "B", "C"]

    # Create a new provider
    provider = parameters.SSMProvider(boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "Parameters": [
            {
                "Name": f"{name}",
                "Type": "String",
                "Value": f"{mock_value}/{name}",
                "Version": mock_version,
                "Selector": f"{mock_name}/{name}:{mock_version}",
                "SourceResult": "string",
                "LastModifiedDate": datetime(2015, 1, 1),
                "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{mock_name}/{name}",
            }
            for name in mock_param_names
        ],
    }
    expected_params = {"Path": mock_name, "Recursive": False, "WithDecryption": False}
    stubber.add_response("get_parameters_by_path", response, expected_params)
    stubber.activate()

    try:
        values = provider.get_multiple(mock_name)

        stubber.assert_no_pending_responses()

        assert len(values) == len(mock_param_names)
        for name in mock_param_names:
            assert name in values
            assert values[name] == f"{mock_value}/{name}"
    finally:
        stubber.deactivate()


def test_ssm_provider_get_multiple_next_token(mock_name, mock_value, mock_version, config):
    """
    Test SSMProvider.get_multiple() with a non-cached path with multiple calls
    """

    mock_param_names = ["A", "B", "C"]

    # Create a new provider
    provider = parameters.SSMProvider(boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)

    # First call
    response = {
        "Parameters": [
            {
                "Name": f"{mock_name}/{name}",
                "Type": "String",
                "Value": f"{mock_value}/{name}",
                "Version": mock_version,
                "Selector": f"{mock_name}/{name}:{mock_version}",
                "SourceResult": "string",
                "LastModifiedDate": datetime(2015, 1, 1),
                "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{mock_name}/{name}",
            }
            for name in mock_param_names[:1]
        ],
        "NextToken": "next_token",
    }
    expected_params = {"Path": mock_name, "Recursive": False, "WithDecryption": False}
    stubber.add_response("get_parameters_by_path", response, expected_params)

    # Second call
    response = {
        "Parameters": [
            {
                "Name": f"{mock_name}/{name}",
                "Type": "String",
                "Value": f"{mock_value}/{name}",
                "Version": mock_version,
                "Selector": f"{mock_name}/{name}:{mock_version}",
                "SourceResult": "string",
                "LastModifiedDate": datetime(2015, 1, 1),
                "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{mock_name}/{name}",
            }
            for name in mock_param_names[1:]
        ],
    }
    expected_params = {"Path": mock_name, "Recursive": False, "WithDecryption": False, "NextToken": "next_token"}
    stubber.add_response("get_parameters_by_path", response, expected_params)
    stubber.activate()

    try:
        values = provider.get_multiple(mock_name)

        stubber.assert_no_pending_responses()

        assert len(values) == len(mock_param_names)
        for name in mock_param_names:
            assert name in values
            assert values[name] == f"{mock_value}/{name}"
    finally:
        stubber.deactivate()


def test_ssm_provider_get_multiple_sdk_options(mock_name, mock_value, mock_version, config):
    """
    Test SSMProvider.get_multiple() with SDK options
    """

    mock_param_names = ["A", "B", "C"]

    # Create a new provider
    provider = parameters.SSMProvider(boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "Parameters": [
            {
                "Name": f"{mock_name}/{name}",
                "Type": "String",
                "Value": f"{mock_value}/{name}",
                "Version": mock_version,
                "Selector": f"{mock_name}/{name}:{mock_version}",
                "SourceResult": "string",
                "LastModifiedDate": datetime(2015, 1, 1),
                "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{mock_name}/{name}",
            }
            for name in mock_param_names
        ],
    }
    expected_params = {"Path": mock_name, "Recursive": False, "WithDecryption": False, "MaxResults": 10}
    stubber.add_response("get_parameters_by_path", response, expected_params)
    stubber.activate()

    try:
        values = provider.get_multiple(mock_name, MaxResults=10)

        stubber.assert_no_pending_responses()

        assert len(values) == len(mock_param_names)
        for name in mock_param_names:
            assert name in values
            assert values[name] == f"{mock_value}/{name}"
    finally:
        stubber.deactivate()


def test_ssm_provider_get_multiple_sdk_options_overwrite(mock_name, mock_value, mock_version, config):
    """
    Test SSMProvider.get_multiple() with SDK options overwritten
    """

    mock_param_names = ["A", "B", "C"]

    # Create a new provider
    provider = parameters.SSMProvider(boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "Parameters": [
            {
                "Name": f"{mock_name}/{name}",
                "Type": "String",
                "Value": f"{mock_value}/{name}",
                "Version": mock_version,
                "Selector": f"{mock_name}/{name}:{mock_version}",
                "SourceResult": "string",
                "LastModifiedDate": datetime(2015, 1, 1),
                "ARN": f"arn:aws:ssm:us-east-2:111122223333:parameter/{mock_name}/{name}",
            }
            for name in mock_param_names
        ],
    }
    expected_params = {"Path": mock_name, "Recursive": False, "WithDecryption": False}
    stubber.add_response("get_parameters_by_path", response, expected_params)
    stubber.activate()

    try:
        values = provider.get_multiple(
            mock_name,
            Path="THIS_SHOULD_BE_OVERWRITTEN",
            Recursive=False,
            WithDecryption=True,
        )

        stubber.assert_no_pending_responses()

        assert len(values) == len(mock_param_names)
        for name in mock_param_names:
            assert name in values
            assert values[name] == f"{mock_value}/{name}"
    finally:
        stubber.deactivate()


def test_secrets_provider_get(mock_name, mock_value, config):
    """
    Test SecretsProvider.get() with a non-cached value
    """

    # Create a new provider
    provider = parameters.SecretsProvider(boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "ARN": f"arn:aws:secretsmanager:us-east-1:132456789012:secret/{mock_name}",
        "Name": mock_name,
        "VersionId": "7a9155b8-2dc9-466e-b4f6-5bc46516c84d",
        "SecretString": mock_value,
        "CreatedDate": datetime(2015, 1, 1),
    }
    expected_params = {"SecretId": mock_name}
    stubber.add_response("get_secret_value", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name)

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secrets_provider_get_binary_secret(mock_name, mock_binary_value, config):
    # GIVEN a new provider
    provider = parameters.SecretsProvider(boto_config=config)
    expected_params = {"SecretId": mock_name}
    expected_response = {
        "ARN": f"arn:aws:secretsmanager:us-east-1:132456789012:secret/{mock_name}",
        "Name": mock_name,
        "VersionId": "edc66e31-3d5f-4276-aaa1-95ed44cfed72",
        "SecretBinary": mock_binary_value,
        "CreatedDate": datetime(2015, 1, 1),
    }

    stubber = stub.Stubber(provider.client)
    stubber.add_response("get_secret_value", expected_response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name)
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()

    assert value == mock_binary_value


def test_secrets_provider_get_with_custom_client(mock_name, mock_value, config):
    """
    Test SecretsProvider.get() with a non-cached value
    """
    client = boto3.client("secretsmanager", config=config)

    # Create a new provider
    provider = parameters.SecretsProvider(boto3_client=client)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "ARN": f"arn:aws:secretsmanager:us-east-1:132456789012:secret/{mock_name}",
        "Name": mock_name,
        "VersionId": "7a9155b8-2dc9-466e-b4f6-5bc46516c84d",
        "SecretString": mock_value,
        "CreatedDate": datetime(2015, 1, 1),
    }
    expected_params = {"SecretId": mock_name}
    stubber.add_response("get_secret_value", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name)

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secrets_provider_get_default_config(monkeypatch, mock_name, mock_value):
    """
    Test SecretsProvider.get() without specifying a config
    """

    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")

    # Create a new provider
    provider = parameters.SecretsProvider()

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "ARN": f"arn:aws:secretsmanager:us-east-1:132456789012:secret/{mock_name}",
        "Name": mock_name,
        "VersionId": "7a9155b8-2dc9-466e-b4f6-5bc46516c84d",
        "SecretString": mock_value,
        "CreatedDate": datetime(2015, 1, 1),
    }
    expected_params = {"SecretId": mock_name}
    stubber.add_response("get_secret_value", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name)

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secrets_provider_get_cached(mock_name, mock_value, config):
    """
    Test SecretsProvider.get() with a cached value
    """

    # Create a new provider
    provider = parameters.SecretsProvider(boto_config=config)

    # Inject value in the internal store
    cache_key = provider._build_cache_key(name=mock_name)
    provider.add_to_cache(key=cache_key, value=mock_value, max_age=60)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    stubber.activate()

    try:
        value = provider.get(mock_name)

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secrets_provider_get_expired(mock_name, mock_value, config):
    """
    Test SecretsProvider.get() with a cached but expired value
    """

    # Create a new provider
    provider = parameters.SecretsProvider(boto_config=config)

    # Inject value in the internal store
    provider.store[(mock_name, None)] = ExpirableValue(mock_value, datetime.now() - timedelta(seconds=60))

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "ARN": f"arn:aws:secretsmanager:us-east-1:132456789012:secret/{mock_name}",
        "Name": mock_name,
        "VersionId": "7a9155b8-2dc9-466e-b4f6-5bc46516c84d",
        "SecretString": mock_value,
        "CreatedDate": datetime(2015, 1, 1),
    }
    expected_params = {"SecretId": mock_name}
    stubber.add_response("get_secret_value", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name)

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secrets_provider_get_sdk_options(mock_name, mock_value, config):
    """
    Test SecretsProvider.get() with custom SDK options
    """

    # Create a new provider
    provider = parameters.SecretsProvider(boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "ARN": f"arn:aws:secretsmanager:us-east-1:132456789012:secret/{mock_name}",
        "Name": mock_name,
        "VersionId": "7a9155b8-2dc9-466e-b4f6-5bc46516c84d",
        "SecretString": mock_value,
        "CreatedDate": datetime(2015, 1, 1),
    }
    expected_params = {"SecretId": mock_name, "VersionId": "7a9155b8-2dc9-466e-b4f6-5bc46516c84d"}
    stubber.add_response("get_secret_value", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name, VersionId="7a9155b8-2dc9-466e-b4f6-5bc46516c84d")

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secrets_provider_get_sdk_options_overwrite(mock_name, mock_value, config):
    """
    Test SecretsProvider.get() with custom SDK options overwritten
    """

    # Create a new provider
    provider = parameters.SecretsProvider(boto_config=config)

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "ARN": f"arn:aws:secretsmanager:us-east-1:132456789012:secret/{mock_name}",
        "Name": mock_name,
        "VersionId": "7a9155b8-2dc9-466e-b4f6-5bc46516c84d",
        "SecretString": mock_value,
        "CreatedDate": datetime(2015, 1, 1),
    }
    expected_params = {"SecretId": mock_name}
    stubber.add_response("get_secret_value", response, expected_params)
    stubber.activate()

    try:
        value = provider.get(mock_name, SecretId="THIS_SHOULD_BE_OVERWRITTEN")

        assert value == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_base_provider_get_exception(mock_name):
    """
    Test BaseProvider.get() that raises an exception
    """

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            assert name == mock_name
            raise Exception("test exception raised")

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            raise NotImplementedError()

    provider = TestProvider()

    with pytest.raises(parameters.GetParameterError) as excinfo:
        provider.get(mock_name)

    assert "test exception raised" in str(excinfo)


def test_base_provider_get_multiple_exception(mock_name):
    """
    Test BaseProvider.get_multiple() that raises an exception
    """

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            raise NotImplementedError()

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            assert path == mock_name
            raise Exception("test exception raised")

    provider = TestProvider()

    with pytest.raises(parameters.GetParameterError) as excinfo:
        provider.get_multiple(mock_name)

    assert "test exception raised" in str(excinfo)


def test_base_provider_get_transform_json(mock_name, mock_value):
    """
    Test BaseProvider.get() with a json transform
    """

    mock_data = json.dumps({mock_name: mock_value})

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            assert name == mock_name
            return mock_data

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            raise NotImplementedError()

    provider = TestProvider()

    value = provider.get(mock_name, transform="json")

    assert isinstance(value, dict)
    assert mock_name in value
    assert value[mock_name] == mock_value


def test_base_provider_get_transform_json_exception(mock_name, mock_value):
    """
    Test BaseProvider.get() with a json transform that raises an exception
    """

    mock_data = json.dumps({mock_name: mock_value}) + "{"

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            assert name == mock_name
            return mock_data

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            raise NotImplementedError()

    provider = TestProvider()

    with pytest.raises(parameters.TransformParameterError) as excinfo:
        provider.get(mock_name, transform="json")

    assert "Extra data" in str(excinfo)


def test_base_provider_get_transform_binary(mock_name, mock_value):
    """
    Test BaseProvider.get() with a binary transform
    """

    mock_binary = mock_value.encode()
    mock_data = base64.b64encode(mock_binary).decode()

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            assert name == mock_name
            return mock_data

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            raise NotImplementedError()

    provider = TestProvider()

    value = provider.get(mock_name, transform="binary")

    assert isinstance(value, bytes)
    assert value == mock_binary


def test_base_provider_get_transform_binary_exception(mock_name):
    """
    Test BaseProvider.get() with a binary transform that raises an exception
    """

    mock_data = "qw"
    print(mock_data)

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            assert name == mock_name
            return mock_data

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            raise NotImplementedError()

    provider = TestProvider()

    with pytest.raises(parameters.TransformParameterError) as excinfo:
        provider.get(mock_name, transform="binary")

    assert "Incorrect padding" in str(excinfo)


def test_base_provider_get_multiple_transform_json(mock_name, mock_value):
    """
    Test BaseProvider.get_multiple() with a json transform
    """

    mock_data = json.dumps({mock_name: mock_value})

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            raise NotImplementedError()

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            assert path == mock_name
            return {"A": mock_data}

    provider = TestProvider()

    value = provider.get_multiple(mock_name, transform="json")

    assert isinstance(value, dict)
    assert value["A"][mock_name] == mock_value


def test_base_provider_get_multiple_transform_json_partial_failure(mock_name, mock_value):
    """
    Test BaseProvider.get_multiple() with a json transform that contains a partial failure
    """

    mock_data = json.dumps({mock_name: mock_value})

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            raise NotImplementedError()

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            assert path == mock_name
            return {"A": mock_data, "B": mock_data + "{"}

    provider = TestProvider()

    value = provider.get_multiple(mock_name, transform="json")

    assert isinstance(value, dict)
    assert value["A"][mock_name] == mock_value
    assert value["B"] is None


def test_base_provider_get_multiple_transform_json_exception(mock_name, mock_value):
    """
    Test BaseProvider.get_multiple() with a json transform that raises an exception
    """

    mock_data = json.dumps({mock_name: mock_value}) + "{"

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            raise NotImplementedError()

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            assert path == mock_name
            return {"A": mock_data}

    provider = TestProvider()

    with pytest.raises(parameters.TransformParameterError) as excinfo:
        provider.get_multiple(mock_name, transform="json", raise_on_transform_error=True)

    assert "Extra data" in str(excinfo)


def test_base_provider_get_multiple_transform_binary(mock_name, mock_value):
    """
    Test BaseProvider.get_multiple() with a binary transform
    """

    mock_binary = mock_value.encode()
    mock_data = base64.b64encode(mock_binary).decode()

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            raise NotImplementedError()

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            assert path == mock_name
            return {"A": mock_data}

    provider = TestProvider()

    value = provider.get_multiple(mock_name, transform="binary")

    assert isinstance(value, dict)
    assert value["A"] == mock_binary


def test_base_provider_get_multiple_transform_binary_partial_failure(mock_name, mock_value):
    """
    Test BaseProvider.get_multiple() with a binary transform that contains a partial failure
    """

    mock_binary = mock_value.encode()
    mock_data_a = base64.b64encode(mock_binary).decode()
    mock_data_b = "qw"

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            raise NotImplementedError()

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            assert path == mock_name
            return {"A": mock_data_a, "B": mock_data_b}

    provider = TestProvider()

    value = provider.get_multiple(mock_name, transform="binary")

    assert isinstance(value, dict)
    assert value["A"] == mock_binary
    assert value["B"] is None


def test_base_provider_get_multiple_transform_binary_exception(mock_name):
    """
    Test BaseProvider.get_multiple() with a binary transform that raises an exception
    """

    mock_data = "qw"

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            raise NotImplementedError()

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            assert path == mock_name
            return {"A": mock_data}

    provider = TestProvider()

    with pytest.raises(parameters.TransformParameterError) as excinfo:
        provider.get_multiple(mock_name, transform="binary", raise_on_transform_error=True)

    assert "Incorrect padding" in str(excinfo)


def test_base_provider_get_multiple_cached(mock_name, mock_value):
    """
    Test BaseProvider.get_multiple() with cached values
    """

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            raise NotImplementedError()

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            raise NotImplementedError()

    provider = TestProvider()

    cache_key = provider._build_cache_key(name=mock_name, is_nested=True)
    provider.add_to_cache(key=cache_key, value={"A": mock_value}, max_age=60)

    value = provider.get_multiple(mock_name)

    assert isinstance(value, dict)
    assert value["A"] == mock_value


def test_base_provider_get_multiple_expired(mock_name, mock_value):
    """
    Test BaseProvider.get_multiple() with expired values
    """

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            raise NotImplementedError()

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            assert path == mock_name
            return {"A": mock_value}

    provider = TestProvider()

    provider.store[(mock_name, None)] = ExpirableValue({"B": mock_value}, datetime.now() - timedelta(seconds=60))

    value = provider.get_multiple(mock_name)

    assert isinstance(value, dict)
    assert value["A"] == mock_value


def test_get_parameter(monkeypatch, mock_name, mock_value):
    """
    Test get_parameter()
    """

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            assert name == mock_name
            return mock_value

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            raise NotImplementedError()

    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "ssm", TestProvider())

    value = parameters.get_parameter(mock_name)

    assert value == mock_value


def test_get_parameters_by_name(monkeypatch, mock_name, mock_value, config):
    params = {mock_name: {}}

    class TestProvider(SSMProvider):
        def __init__(self, boto_config: Config = config, **kwargs):
            super().__init__(boto_config=boto_config, **kwargs)

        def get_parameters_by_name(self, *args, **kwargs) -> dict[str, str] | dict[str, bytes] | dict[str, dict]:
            return {mock_name: mock_value}

    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "ssm", TestProvider())

    values = parameters.get_parameters_by_name(parameters=params)

    assert len(values) == 1
    assert values[mock_name] == mock_value


def test_get_parameters_by_name_with_decrypt_override(monkeypatch, mock_name, mock_value, config):
    # GIVEN 2 out of 3 parameters have decrypt override
    decrypt_param = "/api_key"
    decrypt_param_two = "/another/secret"
    decrypt_params = {decrypt_param: {"decrypt": True}, decrypt_param_two: {"decrypt": True}}
    decrypted_response = "decrypted"
    params = {mock_name: {}, **decrypt_params}

    class TestProvider(SSMProvider):
        def __init__(self, boto_config: Config = config, **kwargs):
            super().__init__(boto_config=boto_config, **kwargs)

        def _get(self, name: str, decrypt: bool = False, **sdk_options) -> str:
            # THEN params with `decrypt` override should use GetParameter` (`_get`)
            assert name in decrypt_params
            assert decrypt
            return decrypted_response

        def _get_parameters_by_name(self, *args, **kwargs) -> tuple[dict[str, Any], list[str]]:
            return {mock_name: mock_value}, []

    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "ssm", TestProvider())

    # WHEN get_parameters_by_name is called
    values = parameters.get_parameters_by_name(parameters=params)

    # THEN all parameters should be merged in the response
    assert len(values) == 3
    assert values[mock_name] == mock_value
    assert values[decrypt_param] == decrypted_response
    assert values[decrypt_param_two] == decrypted_response


def test_get_parameters_by_name_with_override_and_explicit_global(monkeypatch, mock_name, mock_value, config):
    # GIVEN a parameter overrides a default setting
    default_cache_period = 500
    params = {mock_name: {"max_age": 0}, "no-override": {}}

    class TestProvider(SSMProvider):
        def __init__(self, boto_config: Config = config, **kwargs):
            super().__init__(boto_config=boto_config, **kwargs)

        # NOTE: By convention, we check at `_get_parameters_by_name`
        # as that's right before we call SSM, and when options have been merged
        # def _get_parameters_by_name(self, parameters: Dict[str, Dict], raise_on_error: bool = True) -> Dict[str, Any]:
        def _get_parameters_by_name(
            self,
            parameters: dict[str, dict],
            raise_on_error: bool = True,
            decrypt: bool = False,
        ) -> tuple[dict[str, Any], list[str]]:
            # THEN max_age should use no_cache_param override
            assert parameters[mock_name]["max_age"] == 0
            assert parameters["no-override"]["max_age"] == default_cache_period

            return {mock_name: mock_value}, []

    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "ssm", TestProvider())

    # WHEN get_parameters_by_name is called with max_age set to 500 as the default
    parameters.get_parameters_by_name(parameters=params, max_age=default_cache_period)


def test_get_parameters_by_name_with_max_batch(monkeypatch, config):
    # GIVEN a batch of 20 parameters
    params = {f"param_{i}": {} for i in range(20)}

    class TestProvider(SSMProvider):
        def __init__(self, boto_config: Config = config, **kwargs):
            super().__init__(boto_config=boto_config, **kwargs)

        def _get_parameters_by_name(
            self,
            parameters: dict[str, dict],
            raise_on_error: bool = True,
            decrypt: bool = False,
        ) -> tuple[dict[str, Any], list[str]]:
            # THEN we should always split to respect GetParameters max
            assert len(parameters) == self._MAX_GET_PARAMETERS_ITEM
            return {}, []

    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "ssm", TestProvider())

    # WHEN get_parameters_by_name is called
    parameters.get_parameters_by_name(parameters=params)


def test_get_parameters_by_name_chunks(monkeypatch, config):
    # GIVEN a batch of 12 parameters (more than max batch size of 10)
    params = {f"param{i}": {} for i in range(12)}

    class TestProvider(SSMProvider):
        def __init__(self, boto_config: Config = config, **kwargs):
            super().__init__(boto_config=boto_config, **kwargs)

        def _get_parameters_by_name(self, parameters, raise_on_error=True, decrypt=False):
            return {name: f"val_{name}" for name in parameters}, []

    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "ssm", TestProvider())

    # WHEN get_parameters_by_name is called
    result = parameters.get_parameters_by_name(parameters=params)

    # THEN all parameters should be returned across chunks
    assert len(result) == 12


def test_get_parameters_by_name_cache(monkeypatch, mock_name, mock_value, config):
    # GIVEN we have a parameter to fetch but is already in cache
    params = {mock_name: {}}
    cache_key = SSMProvider(boto_config=config)._build_cache_key(name=mock_name, sdk_options={"decrypt": False})

    class TestProvider(SSMProvider):
        def __init__(self, boto_config: Config = config, **kwargs):
            super().__init__(boto_config=boto_config, **kwargs)

        def _get_parameters_by_name(self, *args, **kwargs) -> tuple[dict[str, Any], list[str]]:
            raise RuntimeError("Should not be called if it's in cache")

    provider = TestProvider()
    provider.add_to_cache(key=cache_key, value=mock_value, max_age=10)

    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "ssm", provider)

    # WHEN get_parameters_by_name is called
    provider.get_parameters_by_name(parameters=params)

    # THEN the cache should be used and _get_parameters_by_name should not be called
    assert provider.has_not_expired_in_cache(key=cache_key)


def test_get_parameters_by_name_empty_batch(monkeypatch, config):
    # GIVEN we have an empty dictionary
    params = {}

    class TestProvider(SSMProvider):
        def __init__(self, boto_config: Config = config, **kwargs):
            super().__init__(boto_config=boto_config, **kwargs)

    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "ssm", TestProvider())

    # WHEN get_parameters_by_name is called
    # THEN it should return an empty response
    assert parameters.get_parameters_by_name(parameters=params) == {}


def test_get_parameters_by_name_cache_them_individually_not_batch(monkeypatch, mock_name, mock_version):
    # GIVEN we have a parameter to fetch but is already in cache
    dev_param = f"/dev/{mock_name}"
    prod_param = f"/prod/{mock_name}"
    params = {dev_param: {}, prod_param: {}}

    stub_params = {dev_param: mock_value, prod_param: mock_value}
    stub_response = build_get_parameters_stub(params=stub_params)

    class FakeClient:
        def get_parameters(self, *args, **kwargs):
            return stub_response

    provider = SSMProvider(boto3_client=FakeClient())
    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "ssm", provider)

    # WHEN get_parameters_by_name is called
    provider.get_parameters_by_name(parameters=params)

    # THEN the cache should be populated with each parameter
    assert len(provider.store) == len(params)


def test_get_parameter_new(monkeypatch, mock_name, mock_value):
    """
    Test get_parameter() without a default provider
    """

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            assert name == mock_name
            assert not kwargs["decrypt"]
            return mock_value

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            raise NotImplementedError()

    monkeypatch.setattr(parameters.ssm, "DEFAULT_PROVIDERS", {})
    monkeypatch.setattr(parameters.ssm, "SSMProvider", TestProvider)

    value = parameters.get_parameter(mock_name)

    assert value == mock_value


def test_get_parameters(monkeypatch, mock_name, mock_value):
    """
    Test get_parameters()
    """

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            raise NotImplementedError()

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            assert path == mock_name
            return {"A": mock_value}

    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "ssm", TestProvider())

    values = parameters.get_parameters(mock_name)

    assert len(values) == 1
    assert values["A"] == mock_value


def test_get_parameters_new(monkeypatch, mock_name, mock_value):
    """
    Test get_parameters() without a default provider
    """

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            raise NotImplementedError()

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            assert path == mock_name
            assert kwargs["recursive"]
            assert not kwargs["decrypt"]
            return mock_value

    monkeypatch.setattr(parameters.ssm, "DEFAULT_PROVIDERS", {})
    monkeypatch.setattr(parameters.ssm, "SSMProvider", TestProvider)

    value = parameters.get_parameters(mock_name)

    assert value == mock_value


def test_get_parameters_by_name_new(monkeypatch, mock_name, mock_value, config):
    """
    Test get_parameters_by_name() without a default provider
    """
    params = {mock_name: {}}

    class TestProvider(SSMProvider):
        def __init__(self, boto_config: Config = config, **kwargs):
            super().__init__(boto_config=boto_config, **kwargs)

        def get_parameters_by_name(self, *args, **kwargs) -> dict[str, str] | dict[str, bytes] | dict[str, dict]:
            return {mock_name: mock_value}

    monkeypatch.setattr(parameters.ssm, "DEFAULT_PROVIDERS", {})
    monkeypatch.setattr(parameters.ssm, "SSMProvider", TestProvider)

    value = parameters.get_parameters_by_name(params)

    assert value[mock_name] == mock_value


def test_get_secret(monkeypatch, mock_name, mock_value):
    """
    Test get_secret()
    """

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            assert name == mock_name
            return mock_value

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            raise NotImplementedError()

    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "secrets", TestProvider())

    value = parameters.get_secret(mock_name)

    assert value == mock_value


def test_get_secret_new(monkeypatch, mock_name, mock_value):
    """
    Test get_secret() without a default provider
    """

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            assert name == mock_name
            return mock_value

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            raise NotImplementedError()

    monkeypatch.setattr(parameters.secrets, "DEFAULT_PROVIDERS", {})
    monkeypatch.setattr(parameters.secrets, "SecretsProvider", TestProvider)

    value = parameters.get_secret(mock_name)

    assert value == mock_value


def test_appconf_provider_get_empty_initial_configuration(mock_name, config):
    provider = parameters.AppConfigProvider(environment="dev", application="myapp", boto_config=config)

    with stub.Stubber(provider.client) as stubber:
        stubber.add_response(
            "start_configuration_session",
            {"InitialConfigurationToken": "initial_token"},
            {
                "ConfigurationProfileIdentifier": mock_name,
                "ApplicationIdentifier": "myapp",
                "EnvironmentIdentifier": "dev",
            },
        )
        stubber.add_response(
            "get_latest_configuration",
            {"Configuration": StreamingBody(BytesIO(b""), 0), "NextPollConfigurationToken": "next_token"},
            {"ConfigurationToken": "initial_token"},
        )
        stubber.add_response(
            "get_latest_configuration",
            {"Configuration": StreamingBody(BytesIO(b"{}"), 2), "NextPollConfigurationToken": "last_token"},
            {"ConfigurationToken": "next_token"},
        )

        with pytest.raises(parameters.GetParameterError) as exc_info:
            provider.get(mock_name)

        assert str(exc_info.value) == (
            f"Configuration '{mock_name}' is empty and no cached value is available "
            "for application 'myapp' in environment 'dev'"
        )
        assert provider.get(mock_name) == b"{}"
        stubber.assert_no_pending_responses()


def test_appconf_provider_get_empty_configuration_uses_previous_value(mock_name, config):
    provider = parameters.AppConfigProvider(environment="dev", application="myapp", boto_config=config)

    with stub.Stubber(provider.client) as stubber:
        stubber.add_response("start_configuration_session", {"InitialConfigurationToken": "initial_token"})
        stubber.add_response(
            "get_latest_configuration",
            {"Configuration": StreamingBody(BytesIO(b"{}"), 2), "NextPollConfigurationToken": "next_token"},
            {"ConfigurationToken": "initial_token"},
        )
        stubber.add_response(
            "get_latest_configuration",
            {"Configuration": StreamingBody(BytesIO(b""), 0), "NextPollConfigurationToken": "last_token"},
            {"ConfigurationToken": "next_token"},
        )

        assert provider.get(mock_name) == b"{}"
        assert provider.get(mock_name, force_fetch=True) == b"{}"
        stubber.assert_no_pending_responses()


def test_appconf_provider_get_configuration_json_content_type(mock_name, config):
    """
    Test get_configuration.get with default values
    """

    # Create a new provider
    environment = "dev"
    application = "myapp"
    provider = parameters.AppConfigProvider(environment=environment, application=application, boto_config=config)

    mock_body_json = {"myenvvar1": "Black Panther", "myenvvar2": 3}
    encoded_message = json.dumps(mock_body_json).encode("utf-8")
    mock_value = StreamingBody(BytesIO(encoded_message), len(encoded_message))

    stubber = stub.Stubber(provider.client)
    response_start_config_session = {"InitialConfigurationToken": "initial_token"}
    stubber.add_response("start_configuration_session", response_start_config_session)

    response_get_latest_config = {
        "Configuration": mock_value,
        "NextPollConfigurationToken": "initial_token",
        "ContentType": "application/json",
    }
    stubber.add_response("get_latest_configuration", response_get_latest_config)
    stubber.activate()

    try:
        value = provider.get(
            mock_name,
            transform="json",
            ApplicationIdentifier=application,
            EnvironmentIdentifier=environment,
        )

        assert value == mock_body_json
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_appconf_provider_get_configuration_json_content_type_with_custom_client(mock_name, config):
    """
    Test get_configuration.get with default values
    """

    client = boto3.client("appconfigdata", config=config)

    # Create a new provider
    environment = "dev"
    application = "myapp"
    provider = parameters.AppConfigProvider(environment=environment, application=application, boto3_client=client)

    mock_body_json = {"myenvvar1": "Black Panther", "myenvvar2": 3}
    encoded_message = json.dumps(mock_body_json).encode("utf-8")
    mock_value = StreamingBody(BytesIO(encoded_message), len(encoded_message))

    stubber = stub.Stubber(provider.client)
    response_start_config_session = {"InitialConfigurationToken": "initial_token"}
    stubber.add_response("start_configuration_session", response_start_config_session)

    response_get_latest_config = {
        "Configuration": mock_value,
        "NextPollConfigurationToken": "initial_token",
        "ContentType": "application/json",
    }
    stubber.add_response("get_latest_configuration", response_get_latest_config)
    stubber.activate()

    try:
        value = provider.get(
            mock_name,
            transform="json",
            ApplicationIdentifier=application,
            EnvironmentIdentifier=environment,
        )

        assert value == mock_body_json
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_appconf_provider_get_configuration_no_transform(mock_name, config):
    """
    Test appconfigprovider.get with default values
    """

    # Create a new provider
    environment = "dev"
    application = "myapp"
    provider = parameters.AppConfigProvider(environment=environment, application=application, boto_config=config)

    mock_body_json = {"myenvvar1": "Black Panther", "myenvvar2": 3}
    encoded_message = json.dumps(mock_body_json).encode("utf-8")
    mock_value = StreamingBody(BytesIO(encoded_message), len(encoded_message))

    stubber = stub.Stubber(provider.client)
    response_start_config_session = {"InitialConfigurationToken": "initial_token"}
    stubber.add_response("start_configuration_session", response_start_config_session)

    response_get_latest_config = {
        "Configuration": mock_value,
        "NextPollConfigurationToken": "initial_token",
        "ContentType": "application/json",
    }
    stubber.add_response("get_latest_configuration", response_get_latest_config)
    stubber.activate()

    try:
        value: bytes = provider.get(mock_name)
        str_value = value.decode("utf-8")
        assert str_value == json.dumps(mock_body_json)
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_appconf_provider_multiple_unique_config_names(mock_name, config):
    """
    Test appconfig_provider.get with multiple config names
    """

    # GIVEN a provider instance, we should be able to retrieve multiple appconfig profiles.
    environment = "dev"
    application = "myapp"
    provider = parameters.AppConfigProvider(environment=environment, application=application, boto_config=config)

    mock_body_json_first_call = {"myenvvar1": "Black Panther", "myenvvar2": 3}
    encoded_message_first_call = json.dumps(mock_body_json_first_call).encode("utf-8")
    mock_value_first_call = StreamingBody(BytesIO(encoded_message_first_call), len(encoded_message_first_call))

    mock_body_json_second_call = {"myenvvar1": "Thor", "myenvvar2": 5}
    encoded_message_second_call = json.dumps(mock_body_json_second_call).encode("utf-8")
    mock_value_second_call = StreamingBody(BytesIO(encoded_message_second_call), len(encoded_message_second_call))

    # WHEN making two API calls using the same provider instance.
    stubber = stub.Stubber(provider.client)

    response_get_latest_config_first_call = {
        "Configuration": mock_value_first_call,
        "NextPollConfigurationToken": "initial_token",
        "ContentType": "application/json",
    }

    response_start_config_session = {"InitialConfigurationToken": "initial_token"}
    stubber.add_response("start_configuration_session", response_start_config_session)
    stubber.add_response("get_latest_configuration", response_get_latest_config_first_call)

    response_get_latest_config_second_call = {
        "Configuration": mock_value_second_call,
        "NextPollConfigurationToken": "initial_token",
        "ContentType": "application/json",
    }
    response_start_config_session = {"InitialConfigurationToken": "initial_token"}
    stubber.add_response("start_configuration_session", response_start_config_session)
    stubber.add_response("get_latest_configuration", response_get_latest_config_second_call)

    stubber.activate()

    try:
        # THEN we should expect different return values.
        value_first_call: bytes = provider.get(mock_name)
        value_second_call: bytes = provider.get(f"{mock_name}_ second_config")

        assert value_first_call != value_second_call
        stubber.assert_no_pending_responses()

    finally:
        stubber.deactivate()


def test_appconf_get_app_config_no_transform(monkeypatch, mock_name):
    """
    Test get_app_config()
    """
    mock_body_json = {"myenvvar1": "Black Panther", "myenvvar2": 3}
    mock_body_bytes = str.encode(json.dumps(mock_body_json))

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> bytes:
            assert name == mock_name
            return mock_body_bytes

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            raise NotImplementedError()

    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "appconfig:dev:myapp", TestProvider())

    environment = "dev"
    application = "myapp"
    value = parameters.get_app_config(mock_name, environment=environment, application=application)
    str_value = value.decode("utf-8")
    assert str_value == json.dumps(mock_body_json)
    assert value == mock_body_bytes


def test_appconf_get_app_config_transform_json(monkeypatch, mock_name):
    """
    Test get_app_config()
    """
    mock_body_json = {"myenvvar1": "Black Panther", "myenvvar2": 3}
    mock_body_bytes = str.encode(json.dumps(mock_body_json))

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            assert name == mock_name
            return mock_body_bytes

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            raise NotImplementedError()

    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "appconfig:dev:myapp", TestProvider())

    environment = "dev"
    application = "myapp"
    value = parameters.get_app_config(mock_name, environment=environment, application=application, transform="json")
    assert value == mock_body_json


def test_appconf_get_app_config_new(monkeypatch, mock_name, mock_value):
    # GIVEN
    class TestProvider(BaseProvider):
        def __init__(self, environment: str, application: str):
            super().__init__()

        def get(self, name: str, **kwargs) -> str:
            return mock_value

        def _get(self, name: str, **kwargs) -> str:
            raise NotImplementedError()

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            raise NotImplementedError()

    monkeypatch.setattr(parameters.appconfig, "DEFAULT_PROVIDERS", {})
    monkeypatch.setattr(parameters.appconfig, "AppConfigProvider", TestProvider)

    # WHEN
    value = parameters.get_app_config(mock_name, environment="dev", application="myapp")

    # THEN
    assert parameters.appconfig.DEFAULT_PROVIDERS["appconfig:dev:myapp"] is not None
    assert value == mock_value


@pytest.mark.parametrize(
    "transform,key",
    [("binary", "secret"), ("json", "secret"), ("auto", "secret.binary"), ("auto", "secret.json")],
)
def test_transform_value_invalid_utf8_obeys_error_policy(transform, key):
    value = b"\xff\xfe"

    with pytest.raises(parameters.TransformParameterError) as excinfo:
        parameters.base.transform_value(value, transform=transform, key=key)

    assert isinstance(excinfo.value.__cause__, UnicodeDecodeError)
    assert parameters.base.transform_value(value, transform=transform, key=key, raise_on_transform_error=False) is None


@pytest.mark.parametrize("value", [b"\xff\xfe", b"valid UTF-8"])
@pytest.mark.parametrize("key", ["secret", "secret.bin"])
def test_secret_provider_auto_preserves_unmatched_binary(value, key, config):
    provider = parameters.SecretsProvider(boto_config=config)
    with stub.Stubber(provider.client) as stubber:
        stubber.add_response("get_secret_value", {"SecretBinary": value}, {"SecretId": key})
        assert provider.get(key, transform="auto") == value
        stubber.assert_no_pending_responses()


def test_secret_provider_invalid_utf8_raises_transform_error(config):
    provider = parameters.SecretsProvider(boto_config=config)
    with stub.Stubber(provider.client) as stubber:
        stubber.add_response("get_secret_value", {"SecretBinary": b"\xff\xfe"}, {"SecretId": "secret"})
        with pytest.raises(parameters.TransformParameterError):
            provider.get("secret", transform="binary")
        stubber.assert_no_pending_responses()


def test_appconf_get_app_config_different_environment_and_application(monkeypatch, mock_name):
    # GIVEN a provider that reports which environment/application it was built for
    class TestProvider(BaseProvider):
        def __init__(self, environment: str, application: str):
            super().__init__()
            self.environment = environment
            self.application = application

        def _get(self, name: str, **kwargs) -> str:
            return f"{self.application}/{self.environment}"

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            raise NotImplementedError()

    monkeypatch.setattr(parameters.appconfig, "DEFAULT_PROVIDERS", {})
    monkeypatch.setattr(parameters.appconfig, "AppConfigProvider", TestProvider)

    # WHEN get_app_config is called with different applications and environments
    first = parameters.get_app_config(mock_name, environment="dev", application="app-a", max_age=0)
    second = parameters.get_app_config(mock_name, environment="prod", application="app-b", max_age=0)

    # THEN each call uses its own environment and application
    assert first == "app-a/dev"
    assert second == "app-b/prod"


def test_transform_value_auto(mock_value: str):
    # GIVEN
    json_data = json.dumps({"A": mock_value})
    mock_binary = mock_value.encode()
    binary_data = base64.b64encode(mock_binary).decode()

    # WHEN
    json_value = parameters.base.transform_value(key="/a.json", value=json_data, transform="auto")
    binary_value = parameters.base.transform_value(key="/a.binary", value=binary_data, transform="auto")

    # THEN
    assert isinstance(json_value, dict)
    assert isinstance(binary_value, bytes)
    assert json_value["A"] == mock_value
    assert binary_value == mock_binary


def test_transform_value_auto_incorrect_key(mock_value: str):
    # GIVEN
    mock_key = "/missing/json/suffix"
    json_data = json.dumps({"A": mock_value})

    # WHEN
    value = parameters.base.transform_value(key=mock_key, value=json_data, transform="auto")

    # THEN it should echo back its value
    assert isinstance(value, str)
    assert value == json_data


def test_transform_value_auto_unsupported_transform(mock_value: str):
    # GIVEN
    mock_key = "/a.does_not_exist"
    mock_dict = {"hello": "world"}

    # WHEN
    value = parameters.base.transform_value(key=mock_key, value=mock_value, transform="auto")
    dict_value = parameters.base.transform_value(key=mock_key, value=mock_dict, transform="auto")

    # THEN it should echo back its value
    assert value == mock_value
    assert dict_value == mock_dict


def test_transform_value_json(mock_value):
    """
    Test transform_value() with a json transform
    """

    mock_data = json.dumps({"A": mock_value})

    value = parameters.base.transform_value(mock_data, "json")

    assert isinstance(value, dict)
    assert value["A"] == mock_value


def test_transform_value_json_exception(mock_value):
    """
    Test transform_value() with a json transform that fails
    """

    mock_data = json.dumps({"A": mock_value}) + "{"

    with pytest.raises(parameters.TransformParameterError) as excinfo:
        parameters.base.transform_value(mock_data, "json")

    assert "Extra data" in str(excinfo)


def test_transform_value_binary(mock_value):
    """
    Test transform_value() with a binary transform
    """

    mock_binary = mock_value.encode()
    mock_data = base64.b64encode(mock_binary).decode()

    value = parameters.base.transform_value(mock_data, "binary")

    assert isinstance(value, bytes)
    assert value == mock_binary


def test_transform_value_binary_exception():
    """
    Test transform_value() with a binary transform that fails
    """

    mock_data = "qw"

    with pytest.raises(parameters.TransformParameterError) as excinfo:
        parameters.base.transform_value(mock_data, "binary")

    assert "Incorrect padding" in str(excinfo)


def test_transform_value_ignore_error(mock_value):
    """
    Test transform_value() does not raise errors when raise_on_transform_error is False
    """

    value = parameters.base.transform_value(mock_value, "INCORRECT", raise_on_transform_error=False)

    assert value is None


@pytest.mark.parametrize("extension", ["json", "binary"])
def test_get_transform_method_preserve_auto(extension, mock_name):
    """
    Check if we can auto detect the transform method by the support extensions json / binary
    """
    transform = parameters.base.get_transform_method(f"{mock_name}.{extension}", "auto")

    assert transform == TRANSFORM_METHOD_MAPPING[extension]


def test_base_provider_get_multiple_force_update(mock_name, mock_value):
    """
    Test BaseProvider.get_multiple()  with cached values and force_fetch is True
    """

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            raise NotImplementedError()

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            assert path == mock_name
            return {"A": mock_value}

    provider = TestProvider()

    provider.store[(mock_name, None)] = ExpirableValue({"B": mock_value}, datetime.now() + timedelta(seconds=60))

    value = provider.get_multiple(mock_name, force_fetch=True)

    assert isinstance(value, dict)
    assert value["A"] == mock_value


def test_base_provider_get_force_update(mock_name, mock_value):
    """
    Test BaseProvider.get()  with cached values and force_fetch is True
    """

    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            return mock_value

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            raise NotImplementedError()

    provider = TestProvider()

    provider.store[(mock_name, None)] = ExpirableValue("not-value", datetime.now() + timedelta(seconds=60))

    value = provider.get(mock_name, force_fetch=True)

    assert isinstance(value, str)
    assert value == mock_value


def test_cache_ignores_max_age_zero_or_negative(mock_value, config):
    # GIVEN we have two parameters that shouldn't be cached
    param = "/no_cache"
    provider = SSMProvider(boto_config=config)
    cache_key = (param, None)

    # WHEN a provider adds them into the cache
    provider.add_to_cache(key=cache_key, value=mock_value, max_age=0)
    provider.add_to_cache(key=cache_key, value=mock_value, max_age=-10)

    # THEN they should not be added to the cache
    assert len(provider.store) == 0
    assert provider.has_not_expired_in_cache(cache_key) is False


def test_base_provider_single_and_nested_parameters_cached(mock_name, mock_value):
    # GIVEN a custom provider
    class TestProvider(BaseProvider):
        def _get(self, name: str, **kwargs) -> str:
            raise ValueError("This parameter doesn't exist")

        def _get_multiple(self, path: str, **kwargs) -> dict[str, str]:
            return {"A": mock_value}

    provider = TestProvider()

    # WHEN get_multiple is followed by get with the same name
    # (path vs single parameter name)
    provider.get_multiple(mock_name)

    # THEN get should raise GetParameterError
    # since a path will likely not be a valid parameter
    # see #2438
    with pytest.raises(parameters.exceptions.GetParameterError):
        provider.get(mock_name)


def test_raise_warning_when_using_config_parameter_ssm(config):
    # GIVEN an instance of the provider with config
    # THEN must raise a warning
    with pytest.warns(PowertoolsDeprecationWarning, match="The 'config' parameter is deprecated in V3*"):
        SSMProvider(config=config)


def test_raise_warning_when_using_config_parameter_dynamodb(config):
    # GIVEN an instance of the provider with config
    # THEN must raise a warning
    with pytest.warns(PowertoolsDeprecationWarning, match="The 'config' parameter is deprecated in V3*"):
        DynamoDBProvider(table_name="test", config=config)


def test_raise_warning_when_using_config_parameter_appconfig(config):
    # GIVEN an instance of the provider with config
    # THEN must raise a warning
    with pytest.warns(PowertoolsDeprecationWarning, match="The 'config' parameter is deprecated in V3*"):
        AppConfigProvider(environment="test", config=config)


def test_raise_warning_when_using_config_parameter_secrets(config):
    # GIVEN an instance of the provider with config
    # THEN must raise a warning
    with pytest.warns(PowertoolsDeprecationWarning, match="The 'config' parameter is deprecated in V3*"):
        SecretsProvider(config=config)


def test_secrets_provider_get_multiple_basic(config):
    """
    Test SecretsProvider.get_multiple() with basic functionality
    """
    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # WHEN calling get_multiple with a list of secret names
    secret_names = ["db-password", "api-key"]

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "SecretValues": [
            {
                "ARN": "arn:aws:secretsmanager:us-east-1:132456789012:secret/db-password",
                "Name": "db-password",
                "VersionId": "7a9155b8-2dc9-466e-b4f6-5bc46516c84d",
                "SecretString": "super-secret-password",
                "CreatedDate": datetime(2015, 1, 1),
            },
            {
                "ARN": "arn:aws:secretsmanager:us-east-1:132456789012:secret/api-key",
                "Name": "api-key",
                "VersionId": "8b9266c9-3ed0-577f-c5g7-6cd57627d95e",
                "SecretString": "xxxxxx",
                "CreatedDate": datetime(2015, 1, 1),
            },
        ],
        "Errors": [],
    }
    expected_params = {"Filters": [{"Key": "name", "Values": secret_names}]}
    stubber.add_response("batch_get_secret_value", response, expected_params)
    stubber.activate()

    try:
        # THEN it should return a dictionary with secret names and values
        result = provider.get_multiple(secret_names)

        expected = {"db-password": "super-secret-password", "api-key": "xxxxxx"}
        assert result == expected
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secrets_provider_get_multiple_does_not_mutate_caller_filters(config):
    """
    Test SecretsProvider.get_multiple() leaves the caller's Filters list untouched
    """
    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # GIVEN a shared Filters list, as used in the documentation example
    my_filters = [{"Key": "primary-region", "Values": ["us-east-1"]}]

    # Stub the boto3 client with two paginated-free responses, one per call
    stubber = stub.Stubber(provider.client)
    response_a = {
        "SecretValues": [
            {
                "Name": "a",
                "SecretString": "1",
            },
        ],
        "Errors": [],
    }
    expected_params_a = {
        "Filters": [*my_filters, {"Key": "name", "Values": ["a"]}],
    }
    stubber.add_response("batch_get_secret_value", response_a, expected_params_a)

    response_b = {
        "SecretValues": [
            {
                "Name": "b",
                "SecretString": "2",
            },
        ],
        "Errors": [],
    }
    expected_params_b = {
        "Filters": [*my_filters, {"Key": "name", "Values": ["b"]}],
    }
    stubber.add_response("batch_get_secret_value", response_b, expected_params_b)
    stubber.activate()

    try:
        # WHEN calling get_multiple twice with the same Filters list
        assert provider.get_multiple(["a"], Filters=my_filters) == {"a": "1"}
        assert provider.get_multiple(["b"], Filters=my_filters) == {"b": "2"}
        stubber.assert_no_pending_responses()

        # THEN the caller's list must not have grown stale name filters
        assert my_filters == [{"Key": "primary-region", "Values": ["us-east-1"]}]
    finally:
        stubber.deactivate()


def test_secrets_provider_get_multiple_with_binary(config):
    """
    Test SecretsProvider.get_multiple() with binary secrets
    """
    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # WHEN calling get_multiple with secrets containing binary data
    secret_names = ["binary-secret", "string-secret"]

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "SecretValues": [
            {
                "ARN": "arn:aws:secretsmanager:us-east-1:132456789012:secret/binary-secret",
                "Name": "binary-secret",
                "VersionId": "7a9155b8-2dc9-466e-b4f6-5bc46516c84d",
                "SecretBinary": b"binary-data",
                "CreatedDate": datetime(2015, 1, 1),
            },
            {
                "ARN": "arn:aws:secretsmanager:us-east-1:132456789012:secret/string-secret",
                "Name": "string-secret",
                "VersionId": "8b9266c9-3ed0-577f-c5g7-6cd57627d95e",
                "SecretString": "string-data",
                "CreatedDate": datetime(2015, 1, 1),
            },
        ],
        "Errors": [],
    }
    expected_params = {"Filters": [{"Key": "name", "Values": secret_names}]}
    stubber.add_response("batch_get_secret_value", response, expected_params)
    stubber.activate()

    try:
        # THEN it should return both binary and string secrets correctly
        result = provider.get_multiple(secret_names)

        expected = {"binary-secret": b"binary-data", "string-secret": "string-data"}
        assert result == expected
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secrets_provider_get_multiple_with_pagination(config):
    """
    Test SecretsProvider.get_multiple() with pagination
    """
    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # WHEN calling get_multiple with results that require pagination
    secret_names = ["secret-1", "secret-2", "secret-3"]

    # Stub the boto3 client for first page
    stubber = stub.Stubber(provider.client)

    # First page response
    first_response = {
        "SecretValues": [
            {
                "ARN": "arn:aws:secretsmanager:us-east-1:132456789012:secret/secret-1",
                "Name": "secret-1",
                "VersionId": "7a9155b8-2dc9-466e-b4f6-5bc46516c84d",
                "SecretString": "value-1",
                "CreatedDate": datetime(2015, 1, 1),
            },
            {
                "ARN": "arn:aws:secretsmanager:us-east-1:132456789012:secret/secret-2",
                "Name": "secret-2",
                "VersionId": "8b9266c9-3ed0-577f-c5g7-6cd57627d95e",
                "SecretString": "value-2",
                "CreatedDate": datetime(2015, 1, 1),
            },
        ],
        "NextToken": "next-page-token",
        "Errors": [],
    }
    first_expected_params = {"Filters": [{"Key": "name", "Values": secret_names}]}

    # Second page response
    second_response = {
        "SecretValues": [
            {
                "ARN": "arn:aws:secretsmanager:us-east-1:132456789012:secret/secret-3",
                "Name": "secret-3",
                "VersionId": "9c0377da-4fe1-688g-d6h8-7de68738e06f",
                "SecretString": "value-3",
                "CreatedDate": datetime(2015, 1, 1),
            },
        ],
        "Errors": [],
    }
    second_expected_params = {"Filters": [{"Key": "name", "Values": secret_names}], "NextToken": "next-page-token"}

    stubber.add_response("batch_get_secret_value", first_response, first_expected_params)
    stubber.add_response("batch_get_secret_value", second_response, second_expected_params)
    stubber.activate()

    try:
        # THEN it should return all secrets from both pages
        result = provider.get_multiple(secret_names)

        expected = {"secret-1": "value-1", "secret-2": "value-2", "secret-3": "value-3"}
        assert result == expected
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secrets_provider_get_multiple_sends_at_most_ten_names_per_filter(config):
    """
    Test SecretsProvider.get_multiple() splits more than 10 names across requests,
    since BatchGetSecretValue accepts at most 10 values in a filter
    """
    # GIVEN a SecretsProvider instance and 12 secret names, plus a caller filter
    provider = parameters.SecretsProvider(boto_config=config)
    secret_names = [f"secret-{i:02d}" for i in range(12)]
    caller_filter = {"Key": "tag-key", "Values": ["team"]}

    def response_for(names):
        return {
            "SecretValues": [
                {
                    "ARN": f"arn:aws:secretsmanager:us-east-1:132456789012:secret/{name}",
                    "Name": name,
                    "SecretString": f"value-of-{name}",
                    "CreatedDate": datetime(2015, 1, 1),
                }
                for name in names
            ],
            "Errors": [],
        }

    # THEN the names go out in groups of 10, each request keeping the caller's filter
    stubber = stub.Stubber(provider.client)
    for group in (secret_names[:10], secret_names[10:]):
        stubber.add_response(
            "batch_get_secret_value",
            response_for(group),
            {"Filters": [caller_filter, {"Key": "name", "Values": group}]},
        )
    stubber.activate()

    try:
        # WHEN calling get_multiple
        result = provider.get_multiple(secret_names, Filters=[caller_filter])

        # THEN all 12 secrets are returned
        assert result == {name: f"value-of-{name}" for name in secret_names}
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secrets_provider_get_multiple_with_errors(config):
    """
    Test SecretsProvider.get_multiple() with some secrets failing
    """
    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # WHEN calling get_multiple with some secrets that don't exist
    secret_names = ["good-secret", "bad-secret"]

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "SecretValues": [
            {
                "ARN": "arn:aws:secretsmanager:us-east-1:132456789012:secret/good-secret",
                "Name": "good-secret",
                "VersionId": "7a9155b8-2dc9-466e-b4f6-5bc46516c84d",
                "SecretString": "good-value",
                "CreatedDate": datetime(2015, 1, 1),
            },
        ],
        "Errors": [{"SecretId": "bad-secret", "ErrorCode": "ResourceNotFoundException", "Message": "Secret not found"}],
    }
    expected_params = {"Filters": [{"Key": "name", "Values": secret_names}]}
    stubber.add_response("batch_get_secret_value", response, expected_params)
    stubber.activate()

    try:
        # THEN it should return only successful secrets and log errors
        result = provider.get_multiple(secret_names)

        expected = {"good-secret": "good-value"}
        assert result == expected
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secrets_provider_get_multiple_with_additional_filters(config):
    """
    Test SecretsProvider.get_multiple() with additional filters
    """
    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # WHEN calling get_multiple with additional filters
    secret_names = ["filtered-secret"]
    additional_filters = [{"Key": "primary-region", "Values": ["us-east-1"]}]

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "SecretValues": [
            {
                "ARN": "arn:aws:secretsmanager:us-east-1:132456789012:secret/filtered-secret",
                "Name": "filtered-secret",
                "VersionId": "7a9155b8-2dc9-466e-b4f6-5bc46516c84d",
                "SecretString": "filtered-value",
                "CreatedDate": datetime(2015, 1, 1),
            },
        ],
        "Errors": [],
    }
    expected_params = {
        "Filters": [{"Key": "primary-region", "Values": ["us-east-1"]}, {"Key": "name", "Values": secret_names}],
    }
    stubber.add_response("batch_get_secret_value", response, expected_params)
    stubber.activate()

    try:
        # THEN it should merge filters correctly
        result = provider.get_multiple(secret_names, Filters=additional_filters)

        expected = {"filtered-secret": "filtered-value"}
        assert result == expected
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secrets_provider_get_multiple_with_json_transform(config):
    """
    Test SecretsProvider.get_multiple() with JSON transformation
    """
    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # WHEN calling get_multiple with JSON transform
    secret_names = ["json-secret", "plain-secret"]

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "SecretValues": [
            {
                "ARN": "arn:aws:secretsmanager:us-east-1:132456789012:secret/json-secret",
                "Name": "json-secret",
                "VersionId": "7a9155b8-2dc9-466e-b4f6-5bc46516c84d",
                "SecretString": '{"key": "value", "number": 42}',
                "CreatedDate": datetime(2015, 1, 1),
            },
            {
                "ARN": "arn:aws:secretsmanager:us-east-1:132456789012:secret/plain-secret",
                "Name": "plain-secret",
                "VersionId": "8b9266c9-3ed0-577f-c5g7-6cd57627d95e",
                "SecretString": "plain-text",
                "CreatedDate": datetime(2015, 1, 1),
            },
        ],
        "Errors": [],
    }
    expected_params = {"Filters": [{"Key": "name", "Values": secret_names}]}
    stubber.add_response("batch_get_secret_value", response, expected_params)
    stubber.activate()

    try:
        # THEN it should transform JSON secrets and handle failures gracefully
        result = provider.get_multiple(secret_names, transform="json")

        expected = {
            "json-secret": {"key": "value", "number": 42},
            "plain-secret": None,  # Transform failure should return None
        }
        assert result == expected
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secrets_provider_get_multiple_empty_names(config):
    """
    Test SecretsProvider.get_multiple() with empty names list
    """
    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # WHEN calling get_multiple with empty names list
    # THEN it should raise GetParameterError
    with pytest.raises(GetSecretError, match="You must provide at least one secret name"):
        provider.get_multiple([])


def test_secrets_provider_get_multiple_error_is_get_parameter_error(config):
    """
    Test GetSecretError can be caught as GetParameterError, as the docstrings promise
    """
    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # WHEN get_multiple fails
    # THEN the error is a GetParameterError and is exported from the package
    with pytest.raises(parameters.GetParameterError):
        provider.get_multiple([])
    assert parameters.GetSecretError is GetSecretError


def test_secrets_provider_non_existing_key(config):
    """
    Test SecretsProvider.get_multiple() with additional filters
    """
    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # WHEN calling get_multiple with additional filters that doesnt
    secret_names = ["filtered-secret"]
    additional_filters = [{"Key": "error-region", "Values": ["us-east-1"]}]

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "SecretValues": [
            {
                "ARN": "arn:aws:secretsmanager:us-east-1:132456789012:secret/filtered-secret",
                "Name": "filtered-secret",
                "VersionId": "7a9155b8-2dc9-466e-b4f6-5bc46516c84d",
                "SecretString": "filtered-value",
                "CreatedDate": datetime(2015, 1, 1),
            },
        ],
        "Errors": [],
    }
    expected_params = {
        "Filters": [{"Key": "primary-region", "Values": ["us-east-1"]}, {"Key": "name", "Values": secret_names}],
    }
    stubber.add_response("batch_get_secret_value", response, expected_params)
    stubber.activate()

    # THEN it should raise an exception
    with pytest.raises(GetSecretError, match="Failed to retrieve secrets*"):
        provider.get_multiple(secret_names, Filters=additional_filters)


def test_secrets_provider_get_multiple_caching(config):
    """
    Test SecretsProvider.get_multiple() caching behavior
    """
    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # WHEN calling get_multiple multiple times
    secret_names = ["cached-secret"]

    # Stub the boto3 client for first call only
    stubber = stub.Stubber(provider.client)
    response = {
        "SecretValues": [
            {
                "ARN": "arn:aws:secretsmanager:us-east-1:132456789012:secret/cached-secret",
                "Name": "cached-secret",
                "VersionId": "7a9155b8-2dc9-466e-b4f6-5bc46516c84d",
                "SecretString": "cached-value",
                "CreatedDate": datetime(2015, 1, 1),
            },
        ],
        "Errors": [],
    }
    expected_params = {"Filters": [{"Key": "name", "Values": secret_names}]}
    stubber.add_response("batch_get_secret_value", response, expected_params)
    stubber.activate()

    try:
        # First call - should hit API
        result1 = provider.get_multiple(secret_names, max_age=300)
        expected = {"cached-secret": "cached-value"}
        assert result1 == expected

        # Second call - should use cache (no additional API call)
        result2 = provider.get_multiple(secret_names, max_age=300)
        assert result2 == expected

        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_get_secrets_by_name_helper(monkeypatch, mock_name, mock_value):
    """
    Test get_secrets_by_name helper function
    """

    # GIVEN a mocked SecretsProvider
    class TestProvider:
        def get_multiple(self, names, **kwargs):
            return {name: f"{mock_value}-{name}" for name in names}

    monkeypatch.setattr(parameters.secrets, "DEFAULT_PROVIDERS", {})
    monkeypatch.setattr(parameters.secrets, "SecretsProvider", TestProvider)

    # WHEN calling get_secrets_by_name
    secret_names = ["helper-secret-1", "helper-secret-2"]
    result = parameters.get_secrets_by_name(secret_names)

    # THEN it should return the expected values
    expected = {"helper-secret-1": f"{mock_value}-helper-secret-1", "helper-secret-2": f"{mock_value}-helper-secret-2"}
    assert result == expected


def test_get_secrets_by_name_empty_names():
    """
    Test get_secrets_by_name with empty names list
    """
    # WHEN calling get_secrets_by_name with empty list
    # THEN it should raise GetSecretError
    with pytest.raises(GetSecretError, match="You must provide at least one secret name"):
        parameters.get_secrets_by_name([])


def test_secrets_provider_get_multiple_no_secrets_found(config):
    """
    Test SecretsProvider.get_multiple() when no secrets are found
    """
    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # WHEN calling get_multiple with names that don't match any secrets
    secret_names = ["non-existent-secret"]

    # Stub the boto3 client to return empty results
    stubber = stub.Stubber(provider.client)
    response = {"SecretValues": [], "Errors": []}
    expected_params = {"Filters": [{"Key": "name", "Values": secret_names}]}
    stubber.add_response("batch_get_secret_value", response, expected_params)
    stubber.activate()

    try:
        # THEN it should raise GetSecretError
        with pytest.raises(GetSecretError, match="No secrets found matching the provided names"):
            provider.get_multiple(secret_names)

        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_secrets_provider_get_multiple_with_json_transform_error(config):
    """
    Test SecretsProvider.get_multiple() with JSON transformation
    """
    # GIVEN a SecretsProvider instance
    provider = parameters.SecretsProvider(boto_config=config)

    # WHEN calling get_multiple with JSON transform
    secret_names = ["json-secret", "plain-secret"]

    # Stub the boto3 client
    stubber = stub.Stubber(provider.client)
    response = {
        "SecretValues": [
            {
                "ARN": "arn:aws:secretsmanager:us-east-1:132456789012:secret/json-secret",
                "Name": "json-secret",
                "VersionId": "7a9155b8-2dc9-466e-b4f6-5bc46516c84d",
                "SecretString": '{"key": "value", "number": 42}',
                "CreatedDate": datetime(2015, 1, 1),
            },
            {
                "ARN": "arn:aws:secretsmanager:us-east-1:132456789012:secret/plain-secret",
                "Name": "plain-secret",
                "VersionId": "8b9266c9-3ed0-577f-c5g7-6cd57627d95e",
                "SecretString": "plain-text",
                "CreatedDate": datetime(2015, 1, 1),
            },
        ],
        "Errors": [],
    }
    expected_params = {"Filters": [{"Key": "name", "Values": secret_names}]}
    stubber.add_response("batch_get_secret_value", response, expected_params)
    stubber.activate()

    with pytest.raises(parameters.TransformParameterError):
        provider.get_multiple(secret_names, transform="binary", raise_on_transform_error=True)


def test_ssm_provider_get_parameters_by_name_uses_cache_populated_by_get(mock_name, mock_value, config):
    # GIVEN a parameter fetched and cached through get()
    param = f"/a/{mock_name}"
    get_response = {"Parameter": {"Name": param, "Value": mock_value, "Type": "String", "Version": 1}}

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    # only ONE API call is stubbed: a second call would raise UnStubbedResponseError
    stubber.add_response("get_parameter", get_response, {"Name": param, "WithDecryption": False})
    stubber.activate()

    # WHEN the same parameter is requested through get_parameters_by_name
    try:
        provider.get(param)
        ret = provider.get_parameters_by_name(parameters={param: {}})

        # THEN it is served from cache, without another API call
        assert ret == {param: mock_value}
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_get_uses_cache_populated_by_get_parameters_by_name(mock_name, mock_value, config):
    # GIVEN a parameter fetched and cached through get_parameters_by_name
    param = f"/a/{mock_name}"
    fail = "/does_not_exist"  # stub model doesn't support all-success yet
    stub_response = build_get_parameters_stub(params={param: mock_value}, invalid_parameters=[fail])

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    # only ONE API call is stubbed: a second call would raise UnStubbedResponseError
    stubber.add_response("get_parameters", stub_response, {"Names": [param, fail]})
    stubber.activate()

    # WHEN the same parameter is requested through get()
    try:
        provider.get_parameters_by_name(parameters={param: {}, fail: {}}, raise_on_error=False)
        ret = provider.get(param)

        # THEN it is served from cache, without another API call
        assert ret == mock_value
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_get_parameters_by_name_decrypt_does_not_share_cache(mock_name, mock_value, config):
    # GIVEN a SecureString fetched through get_parameters_by_name with decrypt=True
    param = f"/a/{mock_name}"
    fail = "/does_not_exist"  # stub model doesn't support all-success yet
    decrypted = build_get_parameters_stub(params={param: mock_value}, invalid_parameters=[fail])
    encrypted = build_get_parameters_stub(params={param: "AQICAHg..."}, invalid_parameters=[fail])

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.add_response("get_parameters", decrypted, {"Names": [param, fail], "WithDecryption": True})
    stubber.add_response("get_parameters", encrypted, {"Names": [param, fail]})
    stubber.activate()

    # WHEN the same parameter is requested again without decrypt
    try:
        first = provider.get_parameters_by_name(parameters={param: {}, fail: {}}, decrypt=True, raise_on_error=False)
        second = provider.get_parameters_by_name(parameters={param: {}, fail: {}}, raise_on_error=False)

        # THEN the decrypted value is not served from cache and the API is called again
        assert first[param] == mock_value
        assert second[param] == "AQICAHg..."
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


def test_ssm_provider_get_with_decrypt_does_not_share_cache_with_batch(mock_name, mock_value, config):
    # GIVEN a SecureString fetched through get() with decrypt=True
    param = f"/a/{mock_name}"
    fail = "/does_not_exist"  # stub model doesn't support all-success yet
    get_response = {"Parameter": {"Name": param, "Value": mock_value, "Type": "SecureString", "Version": 1}}
    encrypted = build_get_parameters_stub(params={param: "AQICAHg..."}, invalid_parameters=[fail])

    provider = parameters.SSMProvider(boto_config=config)
    stubber = stub.Stubber(provider.client)
    stubber.add_response("get_parameter", get_response, {"Name": param, "WithDecryption": True})
    stubber.add_response("get_parameters", encrypted, {"Names": [param, fail]})
    stubber.activate()

    # WHEN the same parameter is requested through get_parameters_by_name without decrypt
    try:
        single = provider.get(param, decrypt=True)
        batch = provider.get_parameters_by_name(parameters={param: {}, fail: {}}, raise_on_error=False)

        # THEN the decrypted value is not served from cache and the API is called again
        assert single == mock_value
        assert batch[param] == "AQICAHg..."
        stubber.assert_no_pending_responses()
    finally:
        stubber.deactivate()


@pytest.mark.parametrize("force_fetch", [False, True])
@pytest.mark.parametrize("secret_value", [{"SecretString": "value"}, {"SecretBinary": b"value"}])
def test_secrets_provider_get_multiple_excludes_prefix_matches(config, force_fetch, secret_value):
    provider = parameters.SecretsProvider(boto_config=config)
    names = ["db", "db-password"]
    response = {
        "SecretValues": [{"Name": name, **secret_value} for name in ["db", "db-password", "db2", "db-password-old"]],
    }
    expected_params = {"Filters": [{"Key": "name", "Values": names}]}
    expected = dict.fromkeys(names, next(iter(secret_value.values())))

    with stub.Stubber(provider.client) as stubber:
        stubber.add_response("batch_get_secret_value", response, expected_params)
        assert provider.get_multiple(names) == expected
        if force_fetch:
            stubber.add_response("batch_get_secret_value", response, expected_params)
        assert provider.get_multiple(names, force_fetch=force_fetch) == expected
        key = provider._build_cache_key(name="|".join(sorted(names)), transform=None, is_nested=True)
        assert provider.fetch_from_cache(key) == expected
        stubber.assert_no_pending_responses()


def test_secrets_provider_get_multiple_skips_prefix_only_page(config):
    provider = parameters.SecretsProvider(boto_config=config)
    names = ["db"]
    expected_params = {"Filters": [{"Key": "name", "Values": names}]}
    with stub.Stubber(provider.client) as stubber:
        stubber.add_response(
            "batch_get_secret_value",
            {"SecretValues": [{"Name": "db-old", "SecretString": "not json"}], "NextToken": "next-page"},
            expected_params,
        )
        stubber.add_response(
            "batch_get_secret_value",
            {"SecretValues": [{"Name": "db", "SecretString": '{"enabled": true}'}]},
            {**expected_params, "NextToken": "next-page"},
        )
        assert provider.get_multiple(names, transform="json", raise_on_transform_error=True) == {
            "db": {"enabled": True},
        }
        stubber.assert_no_pending_responses()


def test_secrets_provider_get_multiple_only_prefix_matches(config):
    provider = parameters.SecretsProvider(boto_config=config)
    with stub.Stubber(provider.client) as stubber:
        stubber.add_response(
            "batch_get_secret_value",
            {"SecretValues": [{"Name": "db-old", "SecretString": "value"}]},
            {"Filters": [{"Key": "name", "Values": ["db"]}]},
        )
        with pytest.raises(GetSecretError, match="No secrets found matching the provided names"):
            provider.get_multiple(["db"])
        assert not provider.store
        stubber.assert_no_pending_responses()


SSM_DECRYPT_PARAM_PATH = "/app"
SSM_DECRYPT_PARAM_NAME = "/app/param"
SSM_DECRYPT_PARAM_VALUE = "value"
SSM_DECRYPT_ENTRY_POINTS = [
    "SSMProvider.get",
    "SSMProvider.get_multiple",
    "SSMProvider.get_parameters_by_name",
    "get_parameter",
    "get_parameters",
    "get_parameters_by_name",
]


def stub_ssm_lookup(stubber: stub.Stubber, entry_point: str, decrypt: bool) -> None:
    if entry_point in ("SSMProvider.get", "get_parameter"):
        response = {
            "Parameter": {
                "Name": SSM_DECRYPT_PARAM_NAME,
                "Type": "String",
                "Value": SSM_DECRYPT_PARAM_VALUE,
                "Version": 1,
            },
        }
        stubber.add_response("get_parameter", response, {"Name": SSM_DECRYPT_PARAM_NAME, "WithDecryption": decrypt})
    elif entry_point in ("SSMProvider.get_multiple", "get_parameters"):
        response = {
            "Parameters": [
                {"Name": SSM_DECRYPT_PARAM_NAME, "Type": "String", "Value": SSM_DECRYPT_PARAM_VALUE, "Version": 1},
            ],
        }
        expected_params = {"Path": SSM_DECRYPT_PARAM_PATH, "WithDecryption": decrypt, "Recursive": stub.ANY}
        stubber.add_response("get_parameters_by_path", response, expected_params)
    else:
        expected_params = {"Names": [SSM_DECRYPT_PARAM_NAME]}
        if decrypt:
            expected_params["WithDecryption"] = True
        response = build_get_parameters_stub({SSM_DECRYPT_PARAM_NAME: SSM_DECRYPT_PARAM_VALUE})
        stubber.add_response("get_parameters", response, expected_params)


def call_ssm_lookup(monkeypatch, provider: SSMProvider, entry_point: str, **kwargs) -> Any:
    monkeypatch.setitem(parameters.base.DEFAULT_PROVIDERS, "ssm", provider)
    calls = {
        "SSMProvider.get": lambda: provider.get(SSM_DECRYPT_PARAM_NAME, **kwargs),
        "SSMProvider.get_multiple": lambda: provider.get_multiple(SSM_DECRYPT_PARAM_PATH, **kwargs),
        "SSMProvider.get_parameters_by_name": lambda: provider.get_parameters_by_name(
            parameters={SSM_DECRYPT_PARAM_NAME: {}},
            **kwargs,
        ),
        "get_parameter": lambda: parameters.get_parameter(SSM_DECRYPT_PARAM_NAME, **kwargs),
        "get_parameters": lambda: parameters.get_parameters(SSM_DECRYPT_PARAM_PATH, **kwargs),
        "get_parameters_by_name": lambda: parameters.get_parameters_by_name(
            parameters={SSM_DECRYPT_PARAM_NAME: {}},
            **kwargs,
        ),
    }
    return calls[entry_point]()


@pytest.mark.parametrize("entry_point", SSM_DECRYPT_ENTRY_POINTS)
@pytest.mark.parametrize("env_value", ["", "maybe"])
def test_ssm_lookup_with_invalid_decrypt_env_var_warns_and_does_not_decrypt(
    monkeypatch,
    config,
    entry_point,
    env_value,
):
    # GIVEN POWERTOOLS_PARAMETERS_SSM_DECRYPT is set to an empty or invalid value
    monkeypatch.setenv("POWERTOOLS_PARAMETERS_SSM_DECRYPT", env_value)
    provider = SSMProvider(boto_config=config)

    # WHEN a parameter is fetched without an explicit decrypt argument
    with stub.Stubber(provider.client) as stubber:
        stub_ssm_lookup(stubber, entry_point, decrypt=False)
        with pytest.warns(PowertoolsUserWarning, match="POWERTOOLS_PARAMETERS_SSM_DECRYPT"):
            value = call_ssm_lookup(monkeypatch, provider, entry_point)

        # THEN the lookup succeeds without decryption
        stubber.assert_no_pending_responses()

    assert SSM_DECRYPT_PARAM_VALUE in (value if isinstance(value, str) else list(value.values()))


@pytest.mark.parametrize("entry_point", SSM_DECRYPT_ENTRY_POINTS)
@pytest.mark.parametrize("env_value, expected_decrypt", [("true", True), ("1", True), ("false", False), ("0", False)])
def test_ssm_lookup_with_valid_decrypt_env_var(monkeypatch, config, entry_point, env_value, expected_decrypt):
    # GIVEN POWERTOOLS_PARAMETERS_SSM_DECRYPT is set to a valid boolean value
    monkeypatch.setenv("POWERTOOLS_PARAMETERS_SSM_DECRYPT", env_value)
    provider = SSMProvider(boto_config=config)

    # WHEN a parameter is fetched without an explicit decrypt argument
    with stub.Stubber(provider.client) as stubber:
        stub_ssm_lookup(stubber, entry_point, decrypt=expected_decrypt)
        with warnings.catch_warnings():
            warnings.simplefilter("error", PowertoolsUserWarning)
            call_ssm_lookup(monkeypatch, provider, entry_point)

        # THEN decryption follows the environment variable, with no warning
        stubber.assert_no_pending_responses()


@pytest.mark.parametrize("entry_point", SSM_DECRYPT_ENTRY_POINTS)
@pytest.mark.parametrize("decrypt", [True, False])
def test_ssm_lookup_explicit_decrypt_wins_over_invalid_decrypt_env_var(monkeypatch, config, entry_point, decrypt):
    # GIVEN POWERTOOLS_PARAMETERS_SSM_DECRYPT is set to an invalid value
    monkeypatch.setenv("POWERTOOLS_PARAMETERS_SSM_DECRYPT", "maybe")
    provider = SSMProvider(boto_config=config)

    # WHEN a parameter is fetched with an explicit decrypt argument
    with stub.Stubber(provider.client) as stubber:
        stub_ssm_lookup(stubber, entry_point, decrypt=decrypt)
        with warnings.catch_warnings():
            warnings.simplefilter("error", PowertoolsUserWarning)
            call_ssm_lookup(monkeypatch, provider, entry_point, decrypt=decrypt)

        # THEN the explicit argument is used and the environment variable is not read
        stubber.assert_no_pending_responses()
