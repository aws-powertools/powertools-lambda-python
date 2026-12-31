from __future__ import annotations

import pytest

from aws_lambda_powertools.utilities.data_classes import KafkaEvent
from tests.functional.utils import load_event


def test_kafka_msk_event():
    raw_event = load_event("kafkaEventMsk.json")
    parsed_event = KafkaEvent(raw_event)

    assert parsed_event.event_source == raw_event["eventSource"]
    assert parsed_event.event_source_arn == raw_event["eventSourceArn"]

    bootstrap_servers_raw = raw_event["bootstrapServers"]

    bootstrap_servers_list = raw_event["bootstrapServers"].split(",")

    assert parsed_event.bootstrap_servers == bootstrap_servers_raw
    assert parsed_event.decoded_bootstrap_servers == bootstrap_servers_list

    records = list(parsed_event.records)
    assert len(records) == 4
    record = records[0]
    raw_record = raw_event["records"]["mytopic-0"][0]
    assert record.topic == raw_record["topic"]
    assert record.partition == raw_record["partition"]
    assert record.offset == raw_record["offset"]
    assert record.timestamp == raw_record["timestamp"]
    assert record.timestamp_type == raw_record["timestampType"]
    assert record.decoded_key == b"recordKey"
    assert record.value == raw_record["value"]
    assert record.json_value == {"key": "value"}
    assert record.decoded_headers == {"headerKey": b"headerValue"}
    assert record.decoded_headers["HeaderKey"] == b"headerValue"
    assert record.key_schema_metadata.data_format == raw_record["keySchemaMetadata"]["dataFormat"]
    assert record.key_schema_metadata.schema_id == raw_record["keySchemaMetadata"]["schemaId"]
    assert record.value_schema_metadata.data_format == raw_record["valueSchemaMetadata"]["dataFormat"]
    assert record.value_schema_metadata.schema_id == raw_record["valueSchemaMetadata"]["schemaId"]

    assert parsed_event.record == records[0]
    for i in range(1, 4):
        record = records[i]
        assert record.key is None
        assert record.decoded_headers is not None


def test_kafka_self_managed_event():
    raw_event = load_event("kafkaEventSelfManaged.json")
    parsed_event = KafkaEvent(raw_event)

    assert parsed_event.event_source == raw_event["eventSource"]

    bootstrap_servers_raw = raw_event["bootstrapServers"]

    bootstrap_servers_list = raw_event["bootstrapServers"].split(",")

    assert parsed_event.bootstrap_servers == bootstrap_servers_raw
    assert parsed_event.decoded_bootstrap_servers == bootstrap_servers_list

    records = list(parsed_event.records)
    assert len(records) == 3
    record = records[0]
    raw_record = raw_event["records"]["mytopic-0"][0]
    assert record.topic == raw_record["topic"]
    assert record.partition == raw_record["partition"]
    assert record.offset == raw_record["offset"]
    assert record.timestamp == raw_record["timestamp"]
    assert record.timestamp_type == raw_record["timestampType"]
    assert record.decoded_key == b"recordKey"
    assert record.value == raw_record["value"]
    assert record.json_value == {"key": "value"}
    assert record.decoded_headers == {"headerKey": b"headerValue"}
    assert record.decoded_headers["HeaderKey"] == b"headerValue"
    assert record.key_schema_metadata is None
    assert record.value_schema_metadata is None

    assert parsed_event.record == records[0]

    for i in range(1, 3):
        record = records[i]
        assert record.key is None


@pytest.mark.parametrize("tombstone", [{}, {"value": None}], ids=["value_missing", "value_null"])
@pytest.mark.parametrize("event_file", ["kafkaEventMsk.json", "kafkaEventSelfManaged.json"])
def test_kafka_tombstone_record_has_no_value(event_file, tombstone):
    # GIVEN a tombstone record, which Lambda delivers without a value or with a null one
    raw_event = load_event(event_file)
    raw_record = raw_event["records"]["mytopic-0"][0]
    raw_record.pop("value", None)
    raw_record.update(tombstone)

    # WHEN the event is read through the data class
    record = next(KafkaEvent(raw_event).records)

    # THEN the value fields return None instead of raising, and the key is still decoded
    assert record.value is None
    assert record.decoded_value is None
    assert record.json_value is None
    assert record.decoded_key == b"recordKey"


def test_kafka_record_property_with_stopiteration_error():
    # GIVEN a kafka event with one record
    raw_event = load_event("kafkaEventMsk.json")
    parsed_event = KafkaEvent(raw_event)

    # WHEN calling record property thrice
    # THEN raise StopIteration
    with pytest.raises(StopIteration):
        for _ in range(5):
            assert parsed_event.record.topic is not None
