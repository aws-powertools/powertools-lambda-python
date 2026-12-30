import json
from datetime import datetime
from typing import Any

import boto3
from mypy_boto3_lambda.client import LambdaClient
from mypy_boto3_logs.client import CloudWatchLogsClient
from pydantic import BaseModel
from retry import retry


class Log(BaseModel, extra="allow"):
    level: str
    location: str
    message: dict | str
    timestamp: str
    service: str
    cold_start: bool | None = None
    function_name: str | None = None
    function_memory_size: str | None = None
    function_arn: str | None = None
    function_request_id: str | None = None
    xray_trace_id: str | None = None


class LogFetcher:
    def __init__(
        self,
        function_name: str,
        start_time: datetime,
        log_client: CloudWatchLogsClient | None = None,
        filter_expression: str | None = None,
        minimum_log_entries: int = 1,
        lambda_client: LambdaClient | None = None,
    ):
        """Fetch and expose Powertools for AWS Lambda (Python) Logger logs from CloudWatch Logs

        Parameters
        ----------
        function_name : str
            Name of Lambda function to fetch logs for
        start_time : datetime
            Start date range to filter traces
        log_client : CloudWatchLogsClient | None, optional
            Amazon CloudWatch Logs Client, by default boto3.client('logs)
        filter_expression : str | None, optional
            CloudWatch Logs Filter Pattern expression, by default "message"
        minimum_log_entries: int
            Minimum number of log entries to be retrieved before exhausting retry attempts
        lambda_client : LambdaClient | None, optional
            AWS Lambda client used to find the function's log group, by default boto3.client('lambda')
        """
        self.function_name = function_name
        self.start_time = int(start_time.timestamp())
        self.log_client = log_client or boto3.client("logs")
        self.lambda_client = lambda_client or boto3.client("lambda")
        self.filter_expression = filter_expression or "message"  # Logger message key
        self.log_group = self._resolve_log_group()
        self.minimum_log_entries = minimum_log_entries
        self.logs: list[Log] = self._get_logs()

    def get_log(self, key: str, value: Any | None = None) -> list[Log]:
        """Get logs based on key or key and value

        Parameters
        ----------
        key : str
            Log key name
        value : Any | None, optional
            Log value, by default None

        Returns
        -------
        List[Log]
            List of Log instances
        """
        logs = []
        for log in self.logs:
            log_value = getattr(log, key, None)
            if value is not None and log_value == value:
                logs.append(log)
            elif value is None and hasattr(log, key):
                logs.append(log)
        return logs

    def get_cold_start_log(self) -> list[Log]:
        """Get logs where cold start was true

        Returns
        -------
        List[Log]
            List of Log instances
        """
        return [log for log in self.logs if log.cold_start]

    def have_keys(self, *keys) -> bool:
        """Whether an arbitrary number of key names exist in each log event

        Returns
        -------
        bool
            Whether keys are present
        """
        return all(hasattr(log, key) for log in self.logs for key in keys)

    def _resolve_log_group(self) -> str:
        """The log group the function writes to.

        The E2E stacks give each function a managed log group (see `BaseInfrastructure.create_lambda_functions`),
        so the name is not the `/aws/lambda/<function>` default. Ask Lambda instead of guessing.
        """
        config = self.lambda_client.get_function_configuration(FunctionName=self.function_name)
        return config.get("LoggingConfig", {}).get("LogGroup") or f"/aws/lambda/{self.function_name}"

    def _get_logs(self) -> list[Log]:
        ret = self.log_client.filter_log_events(
            logGroupName=self.log_group,
            startTime=self.start_time,
            filterPattern=self.filter_expression,
        )

        if not ret["events"]:
            raise ValueError("Empty response from Cloudwatch Logs. Repeating...")

        filtered_logs = []
        for event in ret["events"]:
            try:
                message = Log(**json.loads(event["message"]))
            except json.decoder.JSONDecodeError:
                continue
            filtered_logs.append(message)

        if len(filtered_logs) < self.minimum_log_entries:
            raise ValueError(
                f"Number of log entries found doesn't meet minimum required ({self.minimum_log_entries}). Repeating...",
            )

        return filtered_logs

    def __len__(self) -> int:
        return len(self.logs)


@retry(ValueError, delay=2, jitter=1.5, tries=10)
def get_logs(
    function_name: str,
    start_time: datetime,
    minimum_log_entries: int = 1,
    filter_expression: str | None = None,
    log_client: CloudWatchLogsClient | None = None,
) -> LogFetcher:
    """_summary_

    Parameters
    ----------
    function_name : str
        Name of Lambda function to fetch logs for
    start_time : datetime
        Start date range to filter traces
    minimum_log_entries : int
        Minimum number of log entries to be retrieved before exhausting retry attempts
    log_client : CloudWatchLogsClient | None, optional
        Amazon CloudWatch Logs Client, by default boto3.client('logs)
    filter_expression : str | None, optional
        CloudWatch Logs Filter Pattern expression, by default "message"

    Returns
    -------
    LogFetcher
        LogFetcher instance with logs available as properties and methods
    """
    return LogFetcher(
        function_name=function_name,
        start_time=start_time,
        filter_expression=filter_expression,
        log_client=log_client,
        minimum_log_entries=minimum_log_entries,
    )
