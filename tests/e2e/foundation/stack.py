"""CDK stack for the E2E foundation. Deployed by maintainers, not by pytest; see tests/e2e/utils/foundation.py."""

from __future__ import annotations

from typing import TYPE_CHECKING

from aws_cdk import Fn, Stack, Tags
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_elasticache as elasticache
from aws_cdk import aws_elasticloadbalancingv2 as elbv2
from aws_cdk import aws_ssm as ssm

from tests.e2e.utils.foundation import (
    FOUNDATION_ROLE,
    LISTENER_PORT_RANGE,
    PROJECT_TAG,
    PROJECT_TAG_VALUE,
    ROLE_TAG,
    parameter_name,
)

if TYPE_CHECKING:
    from constructs import Construct


class FoundationStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, *, version: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        vpc = ec2.Vpc(
            self,
            "Vpc",
            vpc_name=f"powertools-e2e-{version}",
            nat_gateways=1,
            max_azs=2,
            ip_addresses=ec2.IpAddresses.cidr("172.150.0.0/16"),
            subnet_configuration=[
                ec2.SubnetConfiguration(name="public", subnet_type=ec2.SubnetType.PUBLIC, cidr_mask=24),
                ec2.SubnetConfiguration(name="private", subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS, cidr_mask=24),
            ],
        )

        cache_sg = ec2.SecurityGroup(
            self,
            "CacheSecurityGroup",
            vpc=vpc,
            description="E2E cache, reachable from the VPC",
        )
        cache_sg.add_ingress_rule(ec2.Peer.ipv4(vpc.vpc_cidr_block), ec2.Port.tcp(6379), "Redis from inside the VPC")

        lambda_sg = ec2.SecurityGroup(
            self,
            "LambdaSecurityGroup",
            vpc=vpc,
            description="E2E functions that need the VPC",
            allow_all_outbound=True,
            allow_all_ipv6_outbound=True,
        )

        cache = elasticache.CfnServerlessCache(
            self,
            "Cache",
            engine="redis",
            serverless_cache_name=f"powertools-e2e-{version}",
            security_group_ids=[cache_sg.security_group_id],
            subnet_ids=[subnet.subnet_id for subnet in vpc.private_subnets],
        )

        alb_sg = ec2.SecurityGroup(self, "AlbSecurityGroup", vpc=vpc, description="E2E ALB", allow_all_outbound=True)
        alb_sg.add_ingress_rule(ec2.Peer.any_ipv4(), ec2.Port.tcp(80), "test traffic")
        alb_sg.add_ingress_rule(
            ec2.Peer.any_ipv4(),
            ec2.Port.tcp_range(*LISTENER_PORT_RANGE),
            "one block of listener ports per Python runtime",
        )
        alb = elbv2.ApplicationLoadBalancer(self, "Alb", vpc=vpc, internet_facing=True, security_group=alb_sg)

        published = {
            "vpc-id": vpc.vpc_id,
            "availability-zones": Fn.join(",", vpc.availability_zones),
            "private-subnet-ids": Fn.join(",", [subnet.subnet_id for subnet in vpc.private_subnets]),
            "public-subnet-ids": Fn.join(",", [subnet.subnet_id for subnet in vpc.public_subnets]),
            "lambda-security-group-id": lambda_sg.security_group_id,
            "cache-endpoint": cache.attr_endpoint_address,
            "alb-arn": alb.load_balancer_arn,
            "alb-security-group-id": alb_sg.security_group_id,
            "alb-dns-name": alb.load_balancer_dns_name,
            "alb-canonical-hosted-zone-id": alb.load_balancer_canonical_hosted_zone_id,
        }
        for key, value in published.items():
            ssm.StringParameter(self, f"Param-{key}", parameter_name=parameter_name(version, key), string_value=value)

        Tags.of(self).add(PROJECT_TAG, PROJECT_TAG_VALUE)
        Tags.of(self).add(ROLE_TAG, FOUNDATION_ROLE)
        Tags.of(self).add("powertools:foundation-version", version)
