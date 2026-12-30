"""
Event Source Data Classes utility provides classes self-describing Lambda event sources.

Each class is loaded on first access, so that using one doesn't import all the others.
"""

import importlib
from typing import TYPE_CHECKING

from .event_source import event_source

if TYPE_CHECKING:
    from .alb_event import ALBEvent
    from .api_gateway_proxy_event import APIGatewayProxyEvent, APIGatewayProxyEventV2
    from .api_gateway_websocket_event import APIGatewayWebSocketEvent
    from .appsync_resolver_event import AppSyncResolverEvent
    from .appsync_resolver_events_event import AppSyncResolverEventsEvent
    from .aws_config_rule_event import AWSConfigRuleEvent
    from .bedrock_agent_event import BedrockAgentEvent
    from .bedrock_agent_function_event import BedrockAgentFunctionEvent
    from .cloud_watch_alarm_event import (
        CloudWatchAlarmConfiguration,
        CloudWatchAlarmData,
        CloudWatchAlarmEvent,
        CloudWatchAlarmMetric,
        CloudWatchAlarmMetricStat,
        CloudWatchAlarmState,
    )
    from .cloud_watch_custom_widget_event import CloudWatchDashboardCustomWidgetEvent
    from .cloud_watch_logs_event import CloudWatchLogsEvent
    from .cloudformation_custom_resource_event import CloudFormationCustomResourceEvent
    from .code_deploy_lifecycle_hook_event import CodeDeployLifecycleHookEvent
    from .code_pipeline_job_event import CodePipelineJobEvent
    from .connect_campaign_event import (
        ConnectOutboundCampaignContext,
        ConnectOutboundCampaignCustomerProfile,
        ConnectOutboundCampaignInvocationMetadata,
        ConnectOutboundCampaignItems,
        ConnectOutboundCampaignsEvent,
    )
    from .connect_contact_flow_event import ConnectContactFlowEvent
    from .dynamo_db_stream_event import DynamoDBStreamEvent
    from .event_bridge_event import EventBridgeEvent
    from .event_bridge_v2_event import EventBridgeV2Event
    from .kafka_event import KafkaEvent
    from .kinesis_firehose_event import (
        KinesisFirehoseDataTransformationRecord,
        KinesisFirehoseDataTransformationRecordMetadata,
        KinesisFirehoseDataTransformationResponse,
        KinesisFirehoseEvent,
    )
    from .kinesis_stream_event import KinesisStreamEvent
    from .lambda_function_url_event import LambdaFunctionUrlEvent
    from .s3_batch_operation_event import (
        S3BatchOperationEvent,
        S3BatchOperationResponse,
        S3BatchOperationResponseRecord,
    )
    from .s3_event import S3Event, S3EventBridgeNotificationEvent
    from .secrets_manager_event import SecretsManagerEvent
    from .ses_event import SESEvent
    from .sns_event import SNSEvent
    from .sqs_event import SQSEvent, SQSRecord
    from .transfer_family_event import TransferFamilyAuthorizer, TransferFamilyAuthorizerResponse
    from .vpc_lattice import VPCLatticeEvent, VPCLatticeEventV2

# Exported name -> submodule that defines it. Submodules are imported on first access.
_DATA_CLASS_MODULES = {
    "ALBEvent": "alb_event",
    "APIGatewayProxyEvent": "api_gateway_proxy_event",
    "APIGatewayProxyEventV2": "api_gateway_proxy_event",
    "APIGatewayWebSocketEvent": "api_gateway_websocket_event",
    "AWSConfigRuleEvent": "aws_config_rule_event",
    "AppSyncResolverEvent": "appsync_resolver_event",
    "AppSyncResolverEventsEvent": "appsync_resolver_events_event",
    "BedrockAgentEvent": "bedrock_agent_event",
    "BedrockAgentFunctionEvent": "bedrock_agent_function_event",
    "CloudFormationCustomResourceEvent": "cloudformation_custom_resource_event",
    "CloudWatchAlarmConfiguration": "cloud_watch_alarm_event",
    "CloudWatchAlarmData": "cloud_watch_alarm_event",
    "CloudWatchAlarmEvent": "cloud_watch_alarm_event",
    "CloudWatchAlarmMetric": "cloud_watch_alarm_event",
    "CloudWatchAlarmMetricStat": "cloud_watch_alarm_event",
    "CloudWatchAlarmState": "cloud_watch_alarm_event",
    "CloudWatchDashboardCustomWidgetEvent": "cloud_watch_custom_widget_event",
    "CloudWatchLogsEvent": "cloud_watch_logs_event",
    "CodeDeployLifecycleHookEvent": "code_deploy_lifecycle_hook_event",
    "CodePipelineJobEvent": "code_pipeline_job_event",
    "ConnectContactFlowEvent": "connect_contact_flow_event",
    "ConnectOutboundCampaignContext": "connect_campaign_event",
    "ConnectOutboundCampaignCustomerProfile": "connect_campaign_event",
    "ConnectOutboundCampaignInvocationMetadata": "connect_campaign_event",
    "ConnectOutboundCampaignItems": "connect_campaign_event",
    "ConnectOutboundCampaignsEvent": "connect_campaign_event",
    "DynamoDBStreamEvent": "dynamo_db_stream_event",
    "EventBridgeEvent": "event_bridge_event",
    "EventBridgeV2Event": "event_bridge_v2_event",
    "KafkaEvent": "kafka_event",
    "KinesisFirehoseDataTransformationRecord": "kinesis_firehose_event",
    "KinesisFirehoseDataTransformationRecordMetadata": "kinesis_firehose_event",
    "KinesisFirehoseDataTransformationResponse": "kinesis_firehose_event",
    "KinesisFirehoseEvent": "kinesis_firehose_event",
    "KinesisStreamEvent": "kinesis_stream_event",
    "LambdaFunctionUrlEvent": "lambda_function_url_event",
    "S3BatchOperationEvent": "s3_batch_operation_event",
    "S3BatchOperationResponse": "s3_batch_operation_event",
    "S3BatchOperationResponseRecord": "s3_batch_operation_event",
    "S3Event": "s3_event",
    "S3EventBridgeNotificationEvent": "s3_event",
    "SESEvent": "ses_event",
    "SNSEvent": "sns_event",
    "SQSEvent": "sqs_event",
    "SQSRecord": "sqs_event",
    "SecretsManagerEvent": "secrets_manager_event",
    "TransferFamilyAuthorizer": "transfer_family_event",
    "TransferFamilyAuthorizerResponse": "transfer_family_event",
    "VPCLatticeEvent": "vpc_lattice",
    "VPCLatticeEventV2": "vpc_lattice",
}
# common and shared_functions export nothing here, but were reachable as attributes of the package
_SUBMODULES = frozenset(_DATA_CLASS_MODULES.values()) | {"common", "shared_functions"}


def __getattr__(name: str) -> object:
    if name in _DATA_CLASS_MODULES:
        module = importlib.import_module(f".{_DATA_CLASS_MODULES[name]}", __name__)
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
    "APIGatewayProxyEvent",
    "APIGatewayProxyEventV2",
    "APIGatewayWebSocketEvent",
    "SecretsManagerEvent",
    "AppSyncResolverEvent",
    "AppSyncResolverEventsEvent",
    "ALBEvent",
    "BedrockAgentEvent",
    "BedrockAgentFunctionEvent",
    "CloudWatchAlarmData",
    "CloudWatchAlarmEvent",
    "CloudWatchAlarmMetric",
    "CloudWatchAlarmState",
    "CloudWatchAlarmConfiguration",
    "CloudWatchAlarmMetricStat",
    "CloudWatchDashboardCustomWidgetEvent",
    "CloudWatchLogsEvent",
    "CodeDeployLifecycleHookEvent",
    "CodePipelineJobEvent",
    "ConnectContactFlowEvent",
    "ConnectOutboundCampaignsEvent",
    "ConnectOutboundCampaignInvocationMetadata",
    "ConnectOutboundCampaignContext",
    "ConnectOutboundCampaignItems",
    "ConnectOutboundCampaignCustomerProfile",
    "DynamoDBStreamEvent",
    "EventBridgeEvent",
    "EventBridgeV2Event",
    "KafkaEvent",
    "KinesisFirehoseEvent",
    "KinesisStreamEvent",
    "KinesisFirehoseDataTransformationResponse",
    "KinesisFirehoseDataTransformationRecord",
    "KinesisFirehoseDataTransformationRecordMetadata",
    "LambdaFunctionUrlEvent",
    "S3Event",
    "S3EventBridgeNotificationEvent",
    "S3BatchOperationEvent",
    "S3BatchOperationResponse",
    "S3BatchOperationResponseRecord",
    "SESEvent",
    "SNSEvent",
    "SQSEvent",
    "SQSRecord",
    "event_source",
    "AWSConfigRuleEvent",
    "VPCLatticeEvent",
    "VPCLatticeEventV2",
    "CloudFormationCustomResourceEvent",
    "TransferFamilyAuthorizerResponse",
    "TransferFamilyAuthorizer",
]
