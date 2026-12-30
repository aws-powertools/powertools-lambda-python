"""Event envelopes loaded on first access, so that using one doesn't build the models of all the others."""

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .apigw import ApiGatewayEnvelope
    from .apigw_websocket import ApiGatewayWebSocketEnvelope
    from .apigwv2 import ApiGatewayV2Envelope
    from .base import BaseEnvelope
    from .bedrock_agent import BedrockAgentEnvelope, BedrockAgentFunctionEnvelope
    from .cloudwatch import CloudWatchLogsEnvelope
    from .dynamodb import DynamoDBStreamEnvelope
    from .event_bridge import EventBridgeEnvelope
    from .event_bridge_v2 import EventBridgeV2Envelope
    from .kafka import KafkaEnvelope
    from .kinesis import KinesisDataStreamEnvelope
    from .kinesis_firehose import KinesisFirehoseEnvelope
    from .lambda_function_url import LambdaFunctionUrlEnvelope
    from .sns import SnsEnvelope, SnsSqsEnvelope
    from .sqs import SqsEnvelope
    from .vpc_lattice import VpcLatticeEnvelope
    from .vpc_latticev2 import VpcLatticeV2Envelope

# Exported name -> submodule that defines it. Submodules are imported on first access.
_ENVELOPE_MODULES = {
    "ApiGatewayEnvelope": "apigw",
    "ApiGatewayV2Envelope": "apigwv2",
    "ApiGatewayWebSocketEnvelope": "apigw_websocket",
    "BaseEnvelope": "base",
    "BedrockAgentEnvelope": "bedrock_agent",
    "BedrockAgentFunctionEnvelope": "bedrock_agent",
    "CloudWatchLogsEnvelope": "cloudwatch",
    "DynamoDBStreamEnvelope": "dynamodb",
    "EventBridgeEnvelope": "event_bridge",
    "EventBridgeV2Envelope": "event_bridge_v2",
    "KafkaEnvelope": "kafka",
    "KinesisDataStreamEnvelope": "kinesis",
    "KinesisFirehoseEnvelope": "kinesis_firehose",
    "LambdaFunctionUrlEnvelope": "lambda_function_url",
    "SnsEnvelope": "sns",
    "SnsSqsEnvelope": "sns",
    "SqsEnvelope": "sqs",
    "VpcLatticeEnvelope": "vpc_lattice",
    "VpcLatticeV2Envelope": "vpc_latticev2",
}
_SUBMODULES = frozenset(_ENVELOPE_MODULES.values())


def __getattr__(name: str) -> object:
    if name in _ENVELOPE_MODULES:
        module = importlib.import_module(f".{_ENVELOPE_MODULES[name]}", __name__)
        value = getattr(module, name)
    elif name in _SUBMODULES:
        value = importlib.import_module(f".{name}", __name__)
    else:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__) | _SUBMODULES)


__all__ = [
    "ApiGatewayEnvelope",
    "ApiGatewayV2Envelope",
    "ApiGatewayWebSocketEnvelope",
    "BedrockAgentEnvelope",
    "BedrockAgentFunctionEnvelope",
    "CloudWatchLogsEnvelope",
    "DynamoDBStreamEnvelope",
    "EventBridgeEnvelope",
    "EventBridgeV2Envelope",
    "KinesisDataStreamEnvelope",
    "KinesisFirehoseEnvelope",
    "LambdaFunctionUrlEnvelope",
    "SnsEnvelope",
    "SnsSqsEnvelope",
    "SqsEnvelope",
    "KafkaEnvelope",
    "BaseEnvelope",
    "VpcLatticeEnvelope",
    "VpcLatticeV2Envelope",
]
