from botocore.config import Config

from aws_lambda_powertools.utilities.parameters import SecretsProvider

provider = SecretsProvider(
    boto_config=Config(
        region_name="us-east-1",
        connect_timeout=1,
        read_timeout=2,
        retries={"total_max_attempts": 2},
    ),
    failover_region="us-west-2",
)


def get_api_key(*, refresh: bool = False) -> str:
    value = provider.get("orders/api-key", max_age=60, force_fetch=refresh)
    if not isinstance(value, str):
        raise TypeError("Expected a plaintext API key")
    return value
