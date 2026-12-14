"""The E2E foundation contract (#8995): what the foundation stack publishes, how stacks read it, and that the
Redis and Event Handler stacks no longer create network, cache or load balancer resources. No AWS calls."""

from __future__ import annotations

from unittest.mock import MagicMock, PropertyMock, patch

import pytest
from aws_cdk import App, Environment
from aws_cdk.assertions import Match, Template

from tests.e2e.event_handler.infrastructure import EventHandlerStack
from tests.e2e.foundation.stack import FoundationStack
from tests.e2e.idempotency_redis.infrastructure import IdempotencyRedisServerlessStack
from tests.e2e.utils import infrastructure
from tests.e2e.utils.foundation import Foundation, load_foundation, parameter_name
from tests.e2e.utils.infrastructure import BaseInfrastructure

FAKE = Foundation(
    version="v1",
    vpc_id="vpc-0123456789abcdef0",
    availability_zones=("us-east-1a", "us-east-1b"),
    private_subnet_ids=("subnet-private-a", "subnet-private-b"),
    public_subnet_ids=("subnet-public-a", "subnet-public-b"),
    lambda_security_group_id="sg-lambda",
    cache_endpoint="powertools-e2e-v1.serverless.use1.cache.amazonaws.com",
    alb_arn="arn:aws:elasticloadbalancing:us-east-1:123456789012:loadbalancer/app/e2e/0123456789abcdef",
    alb_security_group_id="sg-alb",
    alb_dns_name="e2e-123.us-east-1.elb.amazonaws.com",
    alb_canonical_hosted_zone_id="Z35SXDOTRQ7X7K",
)


@pytest.fixture
def aws_session():
    session = MagicMock(name="session")
    session.region_name = "us-east-1"
    sts = MagicMock(name="sts")
    sts.get_caller_identity.return_value = {"Account": "123456789012"}
    session.client.side_effect = lambda service: {"sts": sts, "cloudformation": MagicMock(), "ssm": MagicMock()}[
        service
    ]
    with patch.object(infrastructure.boto3.session, "Session", return_value=session):
        yield session


@pytest.fixture
def synth(aws_session, tmp_path):
    """Build a feature stack against the fake foundation and return its template."""
    (tmp_path / "python").mkdir()
    (tmp_path / "python" / "placeholder.py").write_text("")

    def _synth(stack_class):
        with (
            patch.object(infrastructure.LocalLambdaPowertoolsLayer, "build", return_value=str(tmp_path)),
            patch.object(BaseInfrastructure, "foundation", new_callable=PropertyMock, return_value=FAKE),
        ):
            stack = stack_class()
            stack.create_resources()
        return Template.from_stack(stack.stack)

    return _synth


# --- the foundation stack -------------------------------------------------------------------------------------------


def test_foundation_stack_owns_the_network_the_cache_and_the_alb_and_publishes_them():
    app = App()
    stack = FoundationStack(
        app,
        "foundation",
        version="v1",
        env=Environment(account="123456789012", region="us-east-1"),
    )
    template = Template.from_stack(stack)

    template.resource_count_is("AWS::EC2::VPC", 1)
    template.resource_count_is("AWS::EC2::NatGateway", 1)
    template.resource_count_is("AWS::ElastiCache::ServerlessCache", 1)
    template.resource_count_is("AWS::ElasticLoadBalancingV2::LoadBalancer", 1)

    params = template.find_resources("AWS::SSM::Parameter")
    names = sorted(p["Properties"]["Name"] for p in params.values())
    assert names == sorted(parameter_name("v1", key) for key in Foundation.KEYS)

    # every resource is tagged as foundation, so the nightly cleanup leaves it alone
    template.has_resource_properties(
        "AWS::EC2::VPC",
        {
            "Tags": Match.array_with(
                [
                    {"Key": "powertools:foundation-version", "Value": "v1"},
                    {"Key": "powertools:project", "Value": "aws-lambda-powertools-python-e2e"},
                    {"Key": "powertools:role", "Value": "foundation"},
                ],
            ),
        },
    )
    # the ALB accepts the whole per-runtime listener port range
    template.has_resource_properties(
        "AWS::EC2::SecurityGroup",
        {"SecurityGroupIngress": Match.array_with([Match.object_like({"FromPort": 8000, "ToPort": 8999})])},
    )


# --- reading the contract -------------------------------------------------------------------------------------------


def _ssm_with(parameters: dict[str, str]):
    ssm = MagicMock(name="ssm")
    ssm.get_paginator.return_value.paginate.return_value = [
        {"Parameters": [{"Name": parameter_name("v1", k), "Value": v} for k, v in parameters.items()]},
    ]
    return ssm


def test_load_foundation_reads_every_parameter_and_splits_lists():
    published = {
        "vpc-id": FAKE.vpc_id,
        "availability-zones": ",".join(FAKE.availability_zones),
        "private-subnet-ids": ",".join(FAKE.private_subnet_ids),
        "public-subnet-ids": ",".join(FAKE.public_subnet_ids),
        "lambda-security-group-id": FAKE.lambda_security_group_id,
        "cache-endpoint": FAKE.cache_endpoint,
        "alb-arn": FAKE.alb_arn,
        "alb-security-group-id": FAKE.alb_security_group_id,
        "alb-dns-name": FAKE.alb_dns_name,
        "alb-canonical-hosted-zone-id": FAKE.alb_canonical_hosted_zone_id,
    }

    assert load_foundation(_ssm_with(published), version="v1") == FAKE


def test_load_foundation_names_the_missing_parameters():
    with pytest.raises(RuntimeError, match=r"missing SSM parameters \['alb-arn'.*E2E foundation"):
        load_foundation(_ssm_with({"vpc-id": "vpc-1"}), version="v1")


def test_base_infrastructure_reads_the_foundation_once(aws_session, monkeypatch):
    monkeypatch.setenv("POWERTOOLS_E2E_FOUNDATION_VERSION", "v7")
    with patch.object(infrastructure, "load_foundation", return_value=FAKE) as loader:
        stack = IdempotencyRedisServerlessStack()
        assert stack.foundation is FAKE
        assert stack.foundation is FAKE

    loader.assert_called_once()
    assert loader.call_args.kwargs["version"] == "v7"


def test_runtime_ports_are_a_block_of_ten_per_python_version():
    import sys

    base = 8000 + sys.version_info.minor * 10
    assert [BaseInfrastructure.runtime_port(i) for i in (0, 1, 2)] == [base, base + 1, base + 2]
    with pytest.raises(ValueError):
        BaseInfrastructure.runtime_port(10)


def test_a_new_runtime_needs_no_foundation_change():
    # every runtime we could add this decade lands inside the port range the foundation ALB already accepts
    from tests.e2e.utils.foundation import LISTENER_PORT_RANGE

    low, high = LISTENER_PORT_RANGE
    for minor in range(10, 40):
        ports = [BaseInfrastructure.runtime_port(i, minor=minor) for i in range(10)]
        assert ports == list(range(8000 + minor * 10, 8000 + minor * 10 + 10))
        assert all(low <= port <= high for port in ports)
    assert BaseInfrastructure.runtime_port(0, minor=16) == 8160


# --- the stacks that used to build the heavy resources ----------------------------------------------------------------


def test_redis_stack_creates_no_network_or_cache_and_runs_in_the_foundation_vpc(synth):
    template = synth(IdempotencyRedisServerlessStack)

    for heavy in (
        "AWS::EC2::VPC",
        "AWS::EC2::NatGateway",
        "AWS::EC2::SecurityGroup",
        "AWS::ElastiCache::ServerlessCache",
    ):
        template.resource_count_is(heavy, 0)

    functions = template.find_resources("AWS::Lambda::Function")
    assert functions
    for function in functions.values():
        props = function["Properties"]
        assert props["Environment"]["Variables"]["RedisEndpoint"] == FAKE.cache_endpoint
        assert sorted(props["VpcConfig"]["SubnetIds"]) == sorted(FAKE.private_subnet_ids)
        assert props["VpcConfig"]["SecurityGroupIds"] == [FAKE.lambda_security_group_id]


def test_event_handler_stack_adds_listeners_to_the_shared_alb_on_its_runtime_ports(synth):
    template = synth(EventHandlerStack)

    template.resource_count_is("AWS::ElasticLoadBalancingV2::LoadBalancer", 0)
    template.resource_count_is("AWS::EC2::VPC", 0)

    listeners = template.find_resources("AWS::ElasticLoadBalancingV2::Listener")
    assert sorted(listener["Properties"]["Port"] for listener in listeners.values()) == [
        BaseInfrastructure.runtime_port(0),
        BaseInfrastructure.runtime_port(1),
        BaseInfrastructure.runtime_port(2),
    ]
    assert all(listener["Properties"]["LoadBalancerArn"] == FAKE.alb_arn for listener in listeners.values())

    outputs = template.to_json()["Outputs"]
    assert outputs["ALBDnsName"]["Value"] == FAKE.alb_dns_name
    assert outputs["ALBBasicListenerPort"]["Value"] == str(BaseInfrastructure.runtime_port(0))
