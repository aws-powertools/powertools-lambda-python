"""Lifecycle guarantees of the E2E infrastructure helpers, verified without any AWS call.

Covers #8992: the stack name pytest tears down is the one CDK deploys, KMS keys are destroyable, log groups are
managed, and the teardown waits, is idempotent, reports failures and never hides the error that was already propagating.
"""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock, patch

import pytest
from aws_cdk.assertions import Match, Template
from botocore.exceptions import ClientError, WaiterError

from tests.e2e.data_masking.infrastructure import DataMaskingStack
from tests.e2e.utils import infrastructure
from tests.e2e.utils.infrastructure import STACK_SUFFIX_ENV


def _missing_stack_error() -> ClientError:
    return ClientError(
        {"Error": {"Code": "ValidationError", "Message": "Stack with id x does not exist"}},
        "DeleteStack",
    )


@pytest.fixture
def cfn():
    return MagicMock(name="cloudformation")


@pytest.fixture
def aws_session(cfn):
    """boto3 session that never talks to AWS: STS returns a fixed account, CloudFormation is the mock above."""
    session = MagicMock(name="session")
    session.region_name = "us-east-1"
    sts = MagicMock(name="sts")
    sts.get_caller_identity.return_value = {"Account": "123456789012"}
    session.client.side_effect = lambda service: {"sts": sts, "cloudformation": cfn}[service]
    with patch.object(infrastructure.boto3.session, "Session", return_value=session):
        yield session


@pytest.fixture
def data_masking_stack(aws_session, monkeypatch, tmp_path):
    monkeypatch.delenv(STACK_SUFFIX_ENV, raising=False)
    monkeypatch.delenv("GITHUB_RUN_ID", raising=False)
    (tmp_path / "python").mkdir()
    (tmp_path / "python" / "placeholder.py").write_text("")
    with patch.object(infrastructure.LocalLambdaPowertoolsLayer, "build", return_value=str(tmp_path)):
        stack = DataMaskingStack()
        stack.create_resources()
    return stack


# --- stack identity -------------------------------------------------------------------------------------------------


def test_stack_suffix_is_shared_with_the_cdk_subprocess(aws_session, monkeypatch, tmp_path):
    # GIVEN pytest creates the infrastructure without a suffix in the environment
    monkeypatch.delenv(STACK_SUFFIX_ENV, raising=False)
    stack = DataMaskingStack()
    stack._cdk_out_dir = tmp_path  # keep the generated CDK app out of the repo
    stack._stack_outputs_file = str(tmp_path / "stack_outputs.json")
    captured: list[dict] = []

    def fake_subprocess(command, shell, env):
        captured.append(env)
        if "deploy" in command:
            raise subprocess.CalledProcessError(returncode=1, cmd=command)
        return b""

    # WHEN the deploy fails before any outputs file exists
    with patch.object(infrastructure.subprocess, "check_output", side_effect=fake_subprocess):
        with pytest.raises(subprocess.CalledProcessError):
            stack.deploy()

    # THEN both CDK calls received the same suffix pytest used in its stack name
    assert captured and all(env[STACK_SUFFIX_ENV] == stack.stack_suffix for env in captured)
    assert stack.stack_name.endswith(stack.stack_suffix)

    # AND an instance created the way the CDK app does it, with the suffix in the environment, has the same name
    monkeypatch.setenv(STACK_SUFFIX_ENV, stack.stack_suffix)
    assert DataMaskingStack().stack_name == stack.stack_name


def test_teardown_targets_the_deployed_stack_name_after_a_failed_deploy(aws_session, cfn, monkeypatch, tmp_path):
    # GIVEN a deploy that failed, so no outputs file was ever written
    monkeypatch.delenv(STACK_SUFFIX_ENV, raising=False)
    stack = DataMaskingStack()
    stack._cdk_out_dir = tmp_path
    stack._stack_outputs_file = str(tmp_path / "stack_outputs.json")
    with patch.object(infrastructure.subprocess, "check_output", side_effect=subprocess.CalledProcessError(1, "cdk")):
        with pytest.raises(subprocess.CalledProcessError):
            stack.deploy()

    # WHEN the fixture tears down
    stack.delete()

    # THEN CloudFormation is asked to delete exactly the stack name that was handed to CDK
    cfn.delete_stack.assert_called_once_with(StackName=stack.stack_name)


# --- teardown ---------------------------------------------------------------------------------------------------


def test_delete_waits_for_the_stack_to_be_gone(aws_session, cfn):
    stack = DataMaskingStack()

    stack.delete(timeout_seconds=300)

    cfn.delete_stack.assert_called_once_with(StackName=stack.stack_name)
    cfn.get_waiter.assert_called_once_with("stack_delete_complete")
    cfn.get_waiter.return_value.wait.assert_called_once_with(
        StackName=stack.stack_name,
        WaiterConfig={"Delay": 15, "MaxAttempts": 20},
    )


def test_delete_treats_a_missing_stack_as_already_deleted(aws_session, cfn):
    cfn.delete_stack.side_effect = _missing_stack_error()
    stack = DataMaskingStack()

    stack.delete()

    cfn.get_waiter.assert_not_called()


def test_delete_reports_the_stack_and_the_failed_resources_on_timeout(aws_session, cfn):
    cfn.get_waiter.return_value.wait.side_effect = WaiterError(
        name="stack_delete_complete",
        reason="Max attempts exceeded",
        last_response={},
    )
    cfn.describe_stack_events.return_value = {
        "StackEvents": [
            {"LogicalResourceId": "MyVpc", "ResourceType": "AWS::EC2::VPC", "ResourceStatus": "DELETE_IN_PROGRESS"},
            {
                "LogicalResourceId": "MyKMSKey1",
                "ResourceType": "AWS::KMS::Key",
                "ResourceStatus": "DELETE_FAILED",
                "ResourceStatusReason": "Resource handler returned message: key is pending deletion",
            },
        ],
    }
    stack = DataMaskingStack()

    with pytest.raises(RuntimeError) as exc:
        stack.delete(timeout_seconds=60)

    message = str(exc.value)
    assert stack.stack_name in message
    assert "MyKMSKey1 (AWS::KMS::Key): Resource handler returned message: key is pending deletion" in message
    assert "MyVpc" not in message


def test_delete_propagates_an_unexpected_cloudformation_error(aws_session, cfn):
    cfn.delete_stack.side_effect = ClientError({"Error": {"Code": "AccessDenied", "Message": "nope"}}, "DeleteStack")
    stack = DataMaskingStack()

    with pytest.raises(ClientError):
        stack.delete()


def test_cleanup_failure_does_not_hide_the_original_error(aws_session, cfn, caplog):
    cfn.get_waiter.return_value.wait.side_effect = WaiterError(
        name="stack_delete_complete",
        reason="timeout",
        last_response={},
    )
    cfn.describe_stack_events.return_value = {"StackEvents": []}
    stack = DataMaskingStack()

    # WHEN a test fails and the teardown in the fixture's finally block also fails
    with pytest.raises(ValueError, match="the test failed"):
        try:
            raise ValueError("the test failed")
        finally:
            stack.delete(timeout_seconds=15)

    # THEN the test's own error is the one that propagates, and the cleanup failure is logged with the stack name
    assert any(
        stack.stack_name in record.getMessage() and "Cleanup" in record.getMessage() for record in caplog.records
    )


# --- synthesized template ------------------------------------------------------------------------------------------


def test_data_masking_kms_keys_are_deleted_with_the_stack(data_masking_stack):
    template = Template.from_stack(data_masking_stack.stack)

    keys = template.find_resources("AWS::KMS::Key")
    assert len(keys) == 2
    for key in keys.values():
        assert key["DeletionPolicy"] == "Delete"
        assert key["UpdateReplacePolicy"] == "Delete"
        assert key["Properties"]["PendingWindowInDays"] == 7


def test_every_function_gets_exactly_one_managed_log_group(data_masking_stack):
    template = Template.from_stack(data_masking_stack.stack)

    functions = template.find_resources("AWS::Lambda::Function")
    log_groups = template.find_resources("AWS::Logs::LogGroup")
    assert len(functions) >= 1
    assert len(log_groups) == len(functions)
    for group in log_groups.values():
        assert "LogGroupName" not in group["Properties"], "a named group races the one Lambda creates on first invoke"
        assert group["DeletionPolicy"] == "Delete"
    for function in functions.values():
        assert "LogGroup" in function["Properties"]["LoggingConfig"]


def test_resources_are_tagged_with_project_runtime_feature_and_run(data_masking_stack):
    template = Template.from_stack(data_masking_stack.stack)

    template.has_resource_properties(
        "AWS::KMS::Key",
        {
            # CloudFormation tags are emitted sorted by key
            "Tags": Match.array_with(
                [
                    {"Key": "powertools:feature", "Value": "data-masking"},
                    {"Key": "powertools:project", "Value": "aws-lambda-powertools-python-e2e"},
                    {"Key": "powertools:run-id", "Value": data_masking_stack.stack_suffix},
                    {"Key": "powertools:runtime", "Value": Match.string_like_regexp("V3[0-9]+")},
                ],
            ),
        },
    )
