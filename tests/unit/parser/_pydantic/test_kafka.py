from aws_lambda_powertools.utilities.parser import envelopes, parse
from aws_lambda_powertools.utilities.parser.models import (
    KafkaMskEventModel,
    KafkaRecordModel,
    KafkaSelfManagedEventModel,
)
from tests.functional.utils import load_event
from tests.unit.parser._pydantic.schemas import MyLambdaKafkaBusiness


def test_kafka_msk_event_with_envelope():
    raw_event = load_event("kafkaEventMsk.json")
    parsed_event: MyLambdaKafkaBusiness = parse(
        event=raw_event,
        model=MyLambdaKafkaBusiness,
        envelope=envelopes.KafkaEnvelope,
    )
    for i in range(3):
        assert parsed_event[i].key == "value"
    assert len(parsed_event) == 4


def test_kafka_self_managed_event_with_envelope():
    raw_event = load_event("kafkaEventSelfManaged.json")
    parsed_event: MyLambdaKafkaBusiness = parse(
        event=raw_event,
        model=MyLambdaKafkaBusiness,
        envelope=envelopes.KafkaEnvelope,
    )
    for i in range(3):
        assert parsed_event[i].key == "value"
    assert len(parsed_event) == 3


def test_self_managed_kafka_event():
    raw_event = load_event("kafkaEventSelfManaged.json")
    parsed_event: KafkaSelfManagedEventModel = KafkaSelfManagedEventModel(**raw_event)

    assert parsed_event.eventSource == raw_event["eventSource"]

    assert parsed_event.bootstrapServers == raw_event["bootstrapServers"].split(",")

    records = list(parsed_event.records["mytopic-0"])
    assert len(records) == 3
    record: KafkaRecordModel = records[0]
    raw_record = raw_event["records"]["mytopic-0"][0]
    assert record.topic == raw_record["topic"]
    assert record.partition == raw_record["partition"]
    assert record.offset == raw_record["offset"]
    assert record.timestamp is not None
    convert_time = int(round(record.timestamp.timestamp() * 1000))
    assert convert_time == raw_record["timestamp"]
    assert record.timestampType == raw_record["timestampType"]
    assert record.key == b"recordKey"
    assert record.value == '{"key":"value"}'
    assert len(record.headers) == 1
    assert record.headers[0]["headerKey"] == b"headerValue"
    assert record.keySchemaMetadata is None
    assert record.valueSchemaMetadata is None
    record: KafkaRecordModel = records[1]
    assert record.key is None


def test_kafka_msk_event():
    raw_event = load_event("kafkaEventMsk.json")
    parsed_event: KafkaMskEventModel = KafkaMskEventModel(**raw_event)

    assert parsed_event.eventSource == raw_event["eventSource"]
    assert parsed_event.bootstrapServers == raw_event["bootstrapServers"].split(",")
    assert parsed_event.eventSourceArn == raw_event["eventSourceArn"]

    records = list(parsed_event.records["mytopic-0"])
    assert len(records) == 4
    record: KafkaRecordModel = records[0]
    raw_record = raw_event["records"]["mytopic-0"][0]
    assert record.topic == raw_record["topic"]
    assert record.partition == raw_record["partition"]
    assert record.offset == raw_record["offset"]
    assert record.timestamp is not None
    convert_time = int(round(record.timestamp.timestamp() * 1000))
    assert convert_time == raw_record["timestamp"]
    assert record.timestampType == raw_record["timestampType"]
    assert record.key == b"recordKey"
    assert record.value == '{"key":"value"}'
    assert len(record.headers) == 1
    assert record.headers[0]["headerKey"] == b"headerValue"
    assert record.keySchemaMetadata.dataFormat == "AVRO"
    assert record.keySchemaMetadata.schemaId == "1234"
    assert record.valueSchemaMetadata.dataFormat == "AVRO"
    assert record.valueSchemaMetadata.schemaId == "1234"
    for i in range(1, 4):
        record: KafkaRecordModel = records[i]
        assert record.key is None


def test_kafka_event_parsing_does_not_mutate_the_input_event():
    import copy
    import json

    raw_event = load_event("kafkaEventMsk.json")
    original_event = copy.deepcopy(raw_event)

    parsed_event: KafkaMskEventModel = KafkaMskEventModel(**raw_event)

    assert raw_event == original_event
    json.dumps(raw_event)  # header values must stay JSON-serializable lists, not bytes
    records = list(parsed_event.records["mytopic-0"])
    assert records[0].headers[0]["headerKey"] == b"headerValue"
