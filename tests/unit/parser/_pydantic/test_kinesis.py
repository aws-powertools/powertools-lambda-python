from datetime import datetime, timezone

import pytest

from aws_lambda_powertools.utilities.parser import BaseModel, ValidationError, envelopes, parse
from aws_lambda_powertools.utilities.parser.models import (
    KinesisDataStreamModel,
    KinesisDataStreamRecordPayload,
)
from aws_lambda_powertools.utilities.parser.models.cloudwatch import (
    CloudWatchLogsDecode,
)
from aws_lambda_powertools.utilities.parser.models.kinesis import (
    extract_cloudwatch_logs_from_event,
    extract_cloudwatch_logs_from_record,
)
from tests.functional.utils import load_event
from tests.unit.parser._pydantic.schemas import MyKinesisBusiness


def test_kinesis_trigger_bad_base64_event():
    raw_event = load_event("kinesisStreamEvent.json")

    raw_event["Records"][0]["kinesis"]["data"] = "bad"

    with pytest.raises(ValidationError):
        KinesisDataStreamModel(**raw_event)


def test_kinesis_trigger_event():
    raw_event = load_event("kinesisStreamEventOneRecord.json")
    parsed_event: MyKinesisBusiness = parse(
        event=raw_event,
        model=MyKinesisBusiness,
        envelope=envelopes.KinesisDataStreamEnvelope,
    )

    assert len(parsed_event) == 1
    record: KinesisDataStreamModel = parsed_event[0]
    assert record.message == "test message"
    assert record.username == "test"


def test_kinesis_trigger_event_no_envelope():
    raw_event = load_event("kinesisStreamEvent.json")
    parsed_event: KinesisDataStreamModel = KinesisDataStreamModel(**raw_event)

    records = parsed_event.Records
    assert len(records) == 2
    record: KinesisDataStreamModel = records[0]
    raw_record = raw_event["Records"][0]

    assert record.awsRegion == raw_record["awsRegion"]
    assert record.eventID == raw_record["eventID"]
    assert record.eventName == raw_record["eventName"]
    assert record.eventSource == raw_record["eventSource"]
    assert record.eventSourceARN == raw_record["eventSourceARN"]
    assert record.eventVersion == raw_record["eventVersion"]
    assert record.invokeIdentityArn == raw_record["invokeIdentityArn"]

    kinesis: KinesisDataStreamRecordPayload = record.kinesis
    assert kinesis.approximateArrivalTimestamp == raw_record["kinesis"]["approximateArrivalTimestamp"]
    assert kinesis.kinesisSchemaVersion == raw_record["kinesis"]["kinesisSchemaVersion"]
    assert kinesis.partitionKey == raw_record["kinesis"]["partitionKey"]
    assert kinesis.sequenceNumber == raw_record["kinesis"]["sequenceNumber"]
    assert kinesis.data == b"Hello, this is a test."


def test_validate_event_does_not_conform_with_model_no_envelope():
    raw_event: dict = {"hello": "s"}
    with pytest.raises(ValidationError):
        KinesisDataStreamModel(**raw_event)


def test_validate_event_does_not_conform_with_model():
    raw_event: dict = {"hello": "s"}
    with pytest.raises(ValidationError):
        parse(event=raw_event, model=MyKinesisBusiness, envelope=envelopes.KinesisDataStreamEnvelope)


def test_kinesis_stream_event_cloudwatch_logs_data_extraction():
    # GIVEN a KinesisDataStreamModel is instantiated with CloudWatch Logs compressed data
    raw_event = load_event("kinesisStreamCloudWatchLogsEvent.json")
    stream_data = KinesisDataStreamModel(**raw_event)
    single_record = stream_data.Records[0]

    # WHEN we try to extract CloudWatch Logs from KinesisDataStreamRecordPayload model
    extracted_logs = extract_cloudwatch_logs_from_event(stream_data)
    individual_logs = [extract_cloudwatch_logs_from_record(record) for record in stream_data.Records]
    single_log = extract_cloudwatch_logs_from_record(single_record)

    # THEN we should have extracted any potential logs as CloudWatchLogsDecode models
    assert len(extracted_logs) == len(individual_logs)
    assert isinstance(single_log, CloudWatchLogsDecode)


def test_kinesis_stream_event_cloudwatch_logs_data_extraction_fails_with_custom_model():
    # GIVEN a custom model replaces Kinesis Record Data bytes
    class DummyModel(BaseModel): ...

    raw_event = load_event("kinesisStreamCloudWatchLogsEvent.json")
    stream_data = KinesisDataStreamModel(**raw_event)

    # WHEN decompress_zlib_record_data_as_json is used
    # THEN ValueError should be raised
    with pytest.raises(ValueError, match="We can only decompress bytes data"):
        for record in stream_data.Records:
            record.kinesis.data = DummyModel()
            record.decompress_zlib_record_data_as_json()


def test_kinesis_stream_event_with_cloud_watch_logs_data_using_envelope():
    # GIVEN Kinesis Data Stream event with compressed data
    # such as CloudWatch Logs
    raw_event = load_event("kinesisStreamCloudWatchLogsEvent.json")

    # WHEN parsing using KinesisDataStreamEvelope to CloudWatchLogsDecode
    logs = envelopes.KinesisDataStreamEnvelope().parse(raw_event, CloudWatchLogsDecode)

    # THEN logs should be extracted as CloudWatchLogsDecode objects
    assert isinstance(logs[0], CloudWatchLogsDecode)


def test_kinesis_stream_event_with_cloud_watch_logs_data_fails_using_envelope():
    # GIVEN Kinesis Data Stream event with corrupted compressed data
    # such as CloudWatch Logs
    raw_event = load_event("kinesisStreamCloudWatchLogsEvent.json")

    # WHEN parsing using KinesisDataStreamEvelope to CloudWatchLogsDecode
    # and the data is corrupted
    raw_event["Records"][0]["kinesis"]["data"] = "eyJ4eXoiOiAiYWJjIn0KH4sIAK25JWgAA6tWqqisUrJSUEpMSlaq5QIAbdJPfw8AAAA="
    # THEN a ValueError should be thrown
    with pytest.raises(ValueError):
        envelopes.KinesisDataStreamEnvelope().parse(raw_event, CloudWatchLogsDecode)


def test_kinesis_tumbling_window_event():
    raw_event = load_event("kinesisStreamTumblingWindowEvent.json")
    parsed_event = KinesisDataStreamModel(**raw_event)

    assert len(parsed_event.Records) == 1
    assert parsed_event.window is not None
    assert parsed_event.window.start == datetime(2020, 12, 9, 7, 4, tzinfo=timezone.utc)
    assert parsed_event.window.end == datetime(2020, 12, 9, 7, 6, tzinfo=timezone.utc)
    assert parsed_event.state == {"1": 282, "2": 715}
    assert parsed_event.shardId == "shardId-000000000006"
    assert parsed_event.eventSourceARN == "arn:aws:kinesis:us-east-1:123456789012:stream/lambda-stream"
    assert parsed_event.isFinalInvokeForWindow is False
    assert parsed_event.isWindowTerminatedEarly is False


def test_kinesis_event_without_tumbling_window():
    raw_event = load_event("kinesisStreamEventOneRecord.json")
    parsed_event = KinesisDataStreamModel(**raw_event)

    assert parsed_event.window is None
    assert parsed_event.state is None
    assert parsed_event.shardId is None
    assert parsed_event.eventSourceARN is None
    assert parsed_event.isFinalInvokeForWindow is None
    assert parsed_event.isWindowTerminatedEarly is None
