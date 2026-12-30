from aws_cdk import Duration

from tests.e2e.utils.infrastructure import BaseInfrastructure


class IdempotencyRedisServerlessStack(BaseInfrastructure):
    """Functions that talk to the shared ElastiCache Serverless cache from inside the shared VPC.

    The VPC, NAT gateway, security groups and cache live in the foundation stack (tests/e2e/foundation) and are
    resolved through SSM; this stack only creates what is specific to the runtime under test.
    """

    def create_resources(self) -> None:
        self.create_lambda_functions(
            function_props={
                "environment": {"RedisEndpoint": self.foundation.cache_endpoint},
                "vpc": self.foundation_vpc(),
                "security_groups": [self.foundation_lambda_security_group()],
                "timeout": Duration.seconds(10),
            },
        )
