"""Fixtures shared by the E2E infrastructure unit tests: a boto3 session that never talks to AWS."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from tests.e2e.utils import infrastructure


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
