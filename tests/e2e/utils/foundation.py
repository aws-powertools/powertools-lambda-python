"""The E2E foundation: network and shared services deployed once per account and region, resolved through SSM.

Every E2E run used to build its own VPC, NAT gateway, ElastiCache Serverless cache and ALB, per runtime. None of
that is runtime-specific. The foundation stack (``tests/e2e/foundation``) owns them and publishes what the per-run
stacks need under a versioned SSM namespace, so a new version can be built next to the old one and the tests
switched without a window where E2E breaks.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any

FOUNDATION_VERSION_ENV = "POWERTOOLS_E2E_FOUNDATION_VERSION"
DEFAULT_FOUNDATION_VERSION = "v1"
PARAMETER_PREFIX = "/powertools/e2e/foundation"
PROJECT_TAG = "powertools:project"
PROJECT_TAG_VALUE = "aws-lambda-powertools-python-e2e"
ROLE_TAG = "powertools:role"
FOUNDATION_ROLE = "foundation"
# every per-runtime stack owns ten ports in this range on the shared ALB; the foundation security group opens it
LISTENER_PORT_RANGE = (8000, 8999)


def parameter_name(version: str, key: str) -> str:
    return f"{PARAMETER_PREFIX}/{version}/{key}"


@dataclass(frozen=True)
class Foundation:
    version: str
    vpc_id: str
    availability_zones: tuple[str, ...]
    private_subnet_ids: tuple[str, ...]
    public_subnet_ids: tuple[str, ...]
    lambda_security_group_id: str
    cache_endpoint: str
    alb_arn: str
    alb_security_group_id: str
    alb_dns_name: str
    alb_canonical_hosted_zone_id: str

    # SSM key -> attribute, and whether the value is a comma-separated list
    KEYS = {  # noqa: RUF012
        "vpc-id": ("vpc_id", False),
        "availability-zones": ("availability_zones", True),
        "private-subnet-ids": ("private_subnet_ids", True),
        "public-subnet-ids": ("public_subnet_ids", True),
        "lambda-security-group-id": ("lambda_security_group_id", False),
        "cache-endpoint": ("cache_endpoint", False),
        "alb-arn": ("alb_arn", False),
        "alb-security-group-id": ("alb_security_group_id", False),
        "alb-dns-name": ("alb_dns_name", False),
        "alb-canonical-hosted-zone-id": ("alb_canonical_hosted_zone_id", False),
    }


def load_foundation(ssm: Any, version: str = DEFAULT_FOUNDATION_VERSION) -> Foundation:
    """Read every parameter under the version's namespace and build the Foundation, failing loudly if any is missing."""
    prefix = f"{PARAMETER_PREFIX}/{version}/"
    found: dict[str, str] = {}
    for page in ssm.get_paginator("get_parameters_by_path").paginate(Path=prefix.rstrip("/"), Recursive=True):
        for param in page.get("Parameters", []):
            found[param["Name"].removeprefix(prefix)] = param["Value"]

    missing = sorted(set(Foundation.KEYS) - set(found))
    if missing:
        raise RuntimeError(
            f"E2E foundation {version} is incomplete, missing SSM parameters {missing} under {prefix}. "
            "Deploy it with the 'E2E foundation' workflow, or locally with "
            "`cdk deploy --app 'python -m tests.e2e.foundation.app'`.",
        )

    values: dict[str, Any] = {"version": version}
    for key, (attribute, is_list) in Foundation.KEYS.items():
        raw = found[key]
        values[attribute] = tuple(part for part in raw.split(",") if part) if is_list else raw
    return Foundation(**{f.name: values[f.name] for f in fields(Foundation)})
