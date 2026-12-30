from __future__ import annotations

from decimal import Clamped, Context, Inexact, Overflow, Rounded, Underflow

import pytest

from aws_lambda_powertools.utilities.data_classes.dynamo_db_stream_event import (
    DynamoDBRecordEventName,
    DynamoDBStreamEvent,
    StreamRecord,
    StreamViewType,
)
from tests.functional.utils import load_event

DECIMAL_CONTEXT = Context(
    Emin=-128,
    Emax=126,
    prec=38,
    traps=[Clamped, Overflow, Inexact, Rounded, Underflow],
)


def test_dynamodb_stream_trigger_event():
    raw_event = load_event("dynamoStreamEvent.json")
    parsed_event = DynamoDBStreamEvent(raw_event)

    records = list(parsed_event.records)

    record = records[0]
    record_raw = raw_event["Records"][0]
    assert record.aws_region == record_raw["awsRegion"]
    assert record.event_id == record_raw["eventID"]
    assert record.event_name is DynamoDBRecordEventName.INSERT
    assert record.event_source == record_raw["eventSource"]
    assert record.event_source_arn == record_raw["eventSourceARN"]
    assert record.event_version == record_raw["eventVersion"]
    assert record.user_identity == {}
    dynamodb = record.dynamodb
    assert dynamodb is not None
    assert dynamodb.approximate_creation_date_time == record_raw["dynamodb"]["ApproximateCreationDateTime"]
    keys = dynamodb.keys
    assert keys is not None
    assert keys["Id"] == DECIMAL_CONTEXT.create_decimal(101)
    assert dynamodb.new_image.get("Message") == record_raw["dynamodb"]["NewImage"]["Message"]["S"]
    assert dynamodb.old_image == {}
    assert dynamodb.sequence_number == record_raw["dynamodb"]["SequenceNumber"]
    assert dynamodb.size_bytes == record_raw["dynamodb"]["SizeBytes"]
    assert dynamodb.stream_view_type == StreamViewType.NEW_AND_OLD_IMAGES


def test_dynamodb_stream_trigger_with_tumbling_window_event():
    raw_event = load_event("dynamoStreamTumblingWindowEvent.json")
    parsed_event = DynamoDBStreamEvent(raw_event)

    records = list(parsed_event.records)

    record = records[0]
    record_raw = raw_event["Records"][0]
    assert record.aws_region == record_raw["awsRegion"]
    assert record.event_id == record_raw["eventID"]
    assert record.event_name is DynamoDBRecordEventName.INSERT
    assert record.event_source == record_raw["eventSource"]
    assert record.event_source_arn == record_raw["eventSourceARN"]
    assert record.event_version == record_raw["eventVersion"]
    assert record.user_identity == {}
    dynamodb = record.dynamodb
    assert dynamodb is not None
    keys = dynamodb.keys
    assert keys is not None
    assert keys["Id"] == DECIMAL_CONTEXT.create_decimal(101)
    assert dynamodb.new_image.get("Message") == record_raw["dynamodb"]["NewImage"]["Message"]["S"]
    assert dynamodb.old_image == {}
    assert dynamodb.sequence_number == record_raw["dynamodb"]["SequenceNumber"]
    assert dynamodb.size_bytes == record_raw["dynamodb"]["SizeBytes"]
    assert dynamodb.stream_view_type == StreamViewType.NEW_AND_OLD_IMAGES

    assert parsed_event.window.raw_event == raw_event["window"]
    assert parsed_event.window.start == raw_event["window"]["start"]
    assert parsed_event.window.end == raw_event["window"]["end"]
    assert parsed_event.state == raw_event["state"]
    assert parsed_event.shard_id == raw_event["shardId"]
    assert parsed_event.event_source_arn == raw_event["eventSourceARN"]
    assert parsed_event.is_final_invoke_for_window == raw_event["isFinalInvokeForWindow"]
    assert parsed_event.is_window_terminated_early == raw_event["isWindowTerminatedEarly"]


def test_dynamodb_stream_record_deserialization_large_int():
    data = {
        "Keys": {"key1": {"attr1": "value1"}},
        "NewImage": {
            "Name": {"S": "Joe"},
            "Age": {"N": "000000011011111111111111000000000000000000000000000000"},
        },
    }
    record = StreamRecord(data)
    assert record.new_image == {
        "Name": "Joe",
        "Age": DECIMAL_CONTEXT.create_decimal("1.1011111111111111E+46"),
    }


@pytest.mark.parametrize("image", ["Keys", "NewImage", "OldImage"])
def test_dynamodb_stream_record_deserialization_rejects_inexact_numbers(image):
    data = {
        image: {
            "Name": {"S": "Joe"},
            "Age": {"N": "000000011011111111111112222222222221111111111111111111111"},
        },
    }
    record = StreamRecord(data)
    attribute = {"Keys": "keys", "NewImage": "new_image", "OldImage": "old_image"}[image]

    with pytest.raises(Inexact):
        getattr(record, attribute)


def test_dynamodb_stream_record_deserialization_zero_value():
    data = {
        "Keys": {"key1": {"attr1": "value1"}},
        "NewImage": {
            "Name": {"S": "Joe"},
            "Age": {"N": "0"},
        },
    }
    record = StreamRecord(data)
    assert record.new_image == {
        "Name": "Joe",
        "Age": DECIMAL_CONTEXT.create_decimal("0"),
    }


def test_dynamodb_stream_record_deserialization():
    byte_list = [s.encode("utf-8") for s in ["item1", "item2"]]
    decimal_context = Context(
        Emin=-128,
        Emax=126,
        prec=38,
        traps=[Clamped, Overflow, Inexact, Rounded, Underflow],
    )
    data = {
        "Keys": {"key1": {"attr1": "value1"}},
        "NewImage": {
            "Name": {"S": "Joe"},
            "Age": {"N": "35"},
            "TypesMap": {
                "M": {
                    "string": {"S": "value"},
                    "number": {"N": "100"},
                    "bool": {"BOOL": True},
                    "dict": {"M": {"key": {"S": "value"}}},
                    "stringSet": {"SS": ["item1", "item2"]},
                    "numberSet": {"NS": ["100", "200", "300"]},
                    "binary": {"B": b"\x00"},
                    "byteSet": {"BS": byte_list},
                    "list": {"L": [{"S": "item1"}, {"N": "3.14159"}, {"BOOL": False}]},
                    "null": {"NULL": True},
                },
            },
        },
    }
    record = StreamRecord(data)
    assert record.new_image == {
        "Name": "Joe",
        "Age": decimal_context.create_decimal("35"),
        "TypesMap": {
            "string": "value",
            "number": decimal_context.create_decimal("100"),
            "bool": True,
            "dict": {"key": "value"},
            "stringSet": {"item1", "item2"},
            "numberSet": {decimal_context.create_decimal(n) for n in ["100", "200", "300"]},
            "binary": b"\x00",
            "byteSet": set(byte_list),
            "list": ["item1", decimal_context.create_decimal("3.14159"), False],
            "null": None,
        },
    }


def test_dynamodb_stream_record_keys_with_no_keys():
    record = StreamRecord({})
    assert record.keys == {}


def test_dynamodb_stream_record_keys_overrides_dict_wrapper_keys():
    data = {"Keys": {"key1": {"N": "101"}}}
    record = StreamRecord(data)
    assert record.keys != data.keys()


def test_dynamodb_stream_record_decodes_binary_attributes():
    # GIVEN a stream record where binary attributes are base64 strings, as Lambda delivers them
    raw_event = {
        "Records": [
            {
                "eventName": "INSERT",
                "dynamodb": {
                    "Keys": {"Id": {"B": "AAEC"}},
                    "NewImage": {"Id": {"B": "AAEC"}, "Tags": {"BS": ["U3Vubnk=", "UmFpbnk="]}},
                },
            },
        ],
    }

    # WHEN reading the deserialized images
    record = next(DynamoDBStreamEvent(raw_event).records)

    # THEN binary attributes are bytes, as stored in DynamoDB
    assert record.dynamodb.keys == {"Id": b"\x00\x01\x02"}
    assert record.dynamodb.new_image == {"Id": b"\x00\x01\x02", "Tags": {b"Sunny", b"Rainy"}}
