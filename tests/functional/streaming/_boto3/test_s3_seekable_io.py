from __future__ import annotations

import io

import boto3
import pytest
from botocore import stub
from botocore.exceptions import ClientError

from aws_lambda_powertools.utilities.streaming import S3Object
from aws_lambda_powertools.utilities.streaming._s3_seekable_io import _S3SeekableIO
from aws_lambda_powertools.utilities.streaming.compat import PowertoolsStreamingBody
from aws_lambda_powertools.warnings import PowertoolsUserWarning


@pytest.fixture
def s3_client():
    return boto3.client("s3")


@pytest.fixture
def s3_seekable_obj(s3_client):
    return _S3SeekableIO(bucket="bucket", key="key", boto3_client=s3_client)


@pytest.fixture
def s3_client_stub(s3_client):
    s3_stub = stub.Stubber(s3_client)
    s3_stub.activate()
    return s3_stub


def test_seekable(s3_seekable_obj):
    assert s3_seekable_obj.seekable() is True


def test_readable(s3_seekable_obj):
    assert s3_seekable_obj.readable() is True


def test_writeable(s3_seekable_obj):
    assert s3_seekable_obj.writable() is False


def test_tell_is_zero(s3_seekable_obj):
    assert s3_seekable_obj.tell() == 0


def test_seek_set_changes_position(s3_seekable_obj):
    assert s3_seekable_obj.seek(300, io.SEEK_SET) == 300
    assert s3_seekable_obj.tell() == 300


def test_seek_cur_changes_position(s3_seekable_obj):
    assert s3_seekable_obj.seek(200, io.SEEK_CUR) == 200
    assert s3_seekable_obj.seek(100, io.SEEK_CUR) == 300
    assert s3_seekable_obj.tell() == 300


def test_seek_end(s3_seekable_obj, s3_client_stub):
    s3_client_stub.add_response("head_object", {"ContentLength": 1000})

    assert s3_seekable_obj.seek(0, io.SEEK_END) == 1000
    assert s3_seekable_obj.tell() == 1000


def test_size(s3_seekable_obj, s3_client_stub):
    s3_client_stub.add_response("head_object", {"ContentLength": 1000})

    assert s3_seekable_obj.size == 1000


def test_raw_stream_fetches_with_range_header(s3_seekable_obj, s3_client_stub):
    s3_client_stub.add_response(
        "get_object",
        {"Body": ""},
        {"Bucket": s3_seekable_obj.bucket, "Key": s3_seekable_obj.key, "Range": "bytes=0-"},
    )

    assert s3_seekable_obj.raw_stream is not None


def test_raw_stream_fetches_with_range_header_after_seek(s3_seekable_obj, s3_client_stub):
    s3_seekable_obj.seek(100, io.SEEK_SET)

    s3_client_stub.add_response(
        "get_object",
        {"Body": ""},
        {"Bucket": s3_seekable_obj.bucket, "Key": s3_seekable_obj.key, "Range": "bytes=100-"},
    )

    assert s3_seekable_obj.raw_stream is not None


def test_read(s3_seekable_obj, s3_client_stub):
    payload = b"hello world"
    streaming_body = PowertoolsStreamingBody(raw_stream=io.BytesIO(payload), content_length=len(payload))

    s3_client_stub.add_response(
        "get_object",
        {"Body": streaming_body},
        {"Bucket": s3_seekable_obj.bucket, "Key": s3_seekable_obj.key, "Range": "bytes=0-"},
    )

    assert s3_seekable_obj.read(5) == b"hello"
    assert s3_seekable_obj.read(1) == b" "
    assert s3_seekable_obj.read(10) == b"world"
    assert s3_seekable_obj.tell() == len(payload)


def test_readline(s3_seekable_obj, s3_client_stub):
    payload = b"hello world\nworld hello"
    streaming_body = PowertoolsStreamingBody(raw_stream=io.BytesIO(payload), content_length=len(payload))

    s3_client_stub.add_response(
        "get_object",
        {"Body": streaming_body},
        {"Bucket": s3_seekable_obj.bucket, "Key": s3_seekable_obj.key, "Range": "bytes=0-"},
    )

    assert s3_seekable_obj.readline() == b"hello world\n"
    assert s3_seekable_obj.readline() == b"world hello"
    assert s3_seekable_obj.tell() == len(payload)


def test_readlines(s3_seekable_obj, s3_client_stub):
    payload = b"hello world\nworld hello"
    streaming_body = PowertoolsStreamingBody(raw_stream=io.BytesIO(payload), content_length=len(payload))

    s3_client_stub.add_response(
        "get_object",
        {"Body": streaming_body},
        {"Bucket": s3_seekable_obj.bucket, "Key": s3_seekable_obj.key, "Range": "bytes=0-"},
    )

    assert s3_seekable_obj.readlines() == [b"hello world\n", b"world hello"]
    assert s3_seekable_obj.tell() == len(payload)


def test_read_at_end_of_object_returns_empty_bytes(s3_seekable_obj, s3_client_stub):
    s3_client_stub.add_response("head_object", {"ContentLength": 4})
    # S3 rejects a range that starts at the end of the object
    s3_client_stub.add_client_error(
        "get_object",
        service_error_code="InvalidRange",
        http_status_code=416,
        expected_params={"Bucket": s3_seekable_obj.bucket, "Key": s3_seekable_obj.key, "Range": "bytes=4-"},
    )

    s3_seekable_obj.seek(0, io.SEEK_END)

    assert s3_seekable_obj.read() == b""
    assert s3_seekable_obj.tell() == 4


def test_read_empty_object_returns_empty_bytes(s3_seekable_obj, s3_client_stub):
    # S3 rejects any range on an empty object
    s3_client_stub.add_client_error(
        "get_object",
        service_error_code="InvalidRange",
        http_status_code=416,
        expected_params={"Bucket": s3_seekable_obj.bucket, "Key": s3_seekable_obj.key, "Range": "bytes=0-"},
    )

    assert s3_seekable_obj.read() == b""
    assert list(s3_seekable_obj) == []
    assert s3_seekable_obj.tell() == 0


def test_raw_stream_raises_other_client_errors(s3_seekable_obj, s3_client_stub):
    s3_client_stub.add_client_error("get_object", service_error_code="NoSuchKey", http_status_code=404)

    with pytest.raises(ClientError, match="NoSuchKey"):
        s3_seekable_obj.read()


def test_closed(s3_seekable_obj, s3_client_stub):
    s3_seekable_obj.close()

    assert s3_seekable_obj.closed is True
    # Closing an object that was never read must not open a stream just to close it
    s3_client_stub.assert_no_pending_responses()


@pytest.mark.parametrize("stream_class", [_S3SeekableIO, S3Object])
@pytest.mark.parametrize("read_method", ["read", "readline", "readlines", "__next__"])
@pytest.mark.parametrize("initial_state", ["unread", "partially_read", "seeked", "empty"])
def test_reads_after_close_do_not_reopen_stream(s3_client, s3_client_stub, stream_class, read_method, initial_state):
    stream = stream_class(bucket="bucket", key="key", boto3_client=s3_client)
    expected_params = {"Bucket": "bucket", "Key": "key", "Range": "bytes=0-"}

    if initial_state == "empty":
        s3_client_stub.add_client_error(
            "get_object",
            service_error_code="InvalidRange",
            http_status_code=416,
            expected_params=expected_params,
        )
        assert stream.read() == b""
    elif initial_state != "unread":
        payload = b"hello\nworld"
        body = PowertoolsStreamingBody(raw_stream=io.BytesIO(payload), content_length=len(payload))
        s3_client_stub.add_response("get_object", {"Body": body}, expected_params)
        assert stream.read(1) == b"h"
        if initial_state == "seeked":
            stream.seek(3)

    position = stream.tell()
    stream.close()
    stream.close()

    with pytest.raises(ValueError, match="I/O operation on closed file"):
        getattr(stream, read_method)()

    assert stream.closed is True
    assert stream.tell() == position
    # The stub has no queued responses, so any attempt to reopen the stream would fail the test.
    s3_client_stub.assert_no_pending_responses()


def test_context_manager_at_end_of_object(s3_seekable_obj, s3_client_stub):
    s3_client_stub.add_response("head_object", {"ContentLength": 4})

    with s3_seekable_obj as f:
        f.seek(0, io.SEEK_END)

    assert s3_seekable_obj.closed is True


def test_next(s3_seekable_obj, s3_client_stub):
    payload = b"test"
    streaming_body = PowertoolsStreamingBody(raw_stream=io.BytesIO(payload), content_length=len(payload))

    s3_client_stub.add_response(
        "get_object",
        {"Body": streaming_body},
        {"Bucket": s3_seekable_obj.bucket, "Key": s3_seekable_obj.key, "Range": "bytes=0-"},
    )

    assert next(s3_seekable_obj) == b"test"
    with pytest.raises(StopIteration):
        next(s3_seekable_obj)


def test_next_advances_position_without_changing_chunk_size(s3_seekable_obj, s3_client_stub):
    payload = b"a" * 1024 + b"b" * 481
    streaming_body = PowertoolsStreamingBody(raw_stream=io.BytesIO(payload), content_length=len(payload))

    s3_client_stub.add_response(
        "get_object",
        {"Body": streaming_body},
        {"Bucket": s3_seekable_obj.bucket, "Key": s3_seekable_obj.key, "Range": "bytes=0-"},
    )

    assert next(s3_seekable_obj) == payload[:1024]
    assert s3_seekable_obj.tell() == 1024

    assert next(s3_seekable_obj) == payload[1024:]
    assert s3_seekable_obj.tell() == len(payload)

    with pytest.raises(StopIteration):
        next(s3_seekable_obj)


def test_iter_returns_self(s3_seekable_obj):
    assert iter(s3_seekable_obj) is s3_seekable_obj


def test_seek_after_partial_iteration_reads_from_correct_position(s3_seekable_obj, s3_client_stub):
    payload = bytes(range(256)) * 8
    streaming_body = PowertoolsStreamingBody(raw_stream=io.BytesIO(payload), content_length=len(payload))

    s3_client_stub.add_response(
        "get_object",
        {"Body": streaming_body},
        {"Bucket": s3_seekable_obj.bucket, "Key": s3_seekable_obj.key, "Range": "bytes=0-"},
    )

    assert next(s3_seekable_obj) == payload[:1024]
    assert s3_seekable_obj.seek(5, io.SEEK_CUR) == 1029

    remaining_payload = payload[1029:]
    resumed_streaming_body = PowertoolsStreamingBody(
        raw_stream=io.BytesIO(remaining_payload),
        content_length=len(remaining_payload),
    )
    s3_client_stub.add_response(
        "get_object",
        {"Body": resumed_streaming_body},
        {
            "Bucket": s3_seekable_obj.bucket,
            "Key": s3_seekable_obj.key,
            "Range": "bytes=1029-",
        },
    )

    assert s3_seekable_obj.read(7) == payload[1029:1036]
    assert s3_seekable_obj.tell() == 1036


def test_context_manager(s3_seekable_obj, s3_client_stub):
    payload = b"test"
    streaming_body = PowertoolsStreamingBody(raw_stream=io.BytesIO(payload), content_length=len(payload))

    s3_client_stub.add_response(
        "get_object",
        {"Body": streaming_body},
        {"Bucket": s3_seekable_obj.bucket, "Key": s3_seekable_obj.key, "Range": "bytes=0-"},
    )

    with s3_seekable_obj as f:
        assert f.read(4) == b"test"

    assert s3_seekable_obj.closed is True


def test_fileno(s3_seekable_obj):
    with pytest.raises(NotImplementedError):
        s3_seekable_obj.fileno()


def test_flush(s3_seekable_obj):
    with pytest.raises(NotImplementedError):
        s3_seekable_obj.flush()


def test_isatty(s3_seekable_obj):
    assert s3_seekable_obj.isatty() is False


def test_truncate(s3_seekable_obj):
    with pytest.raises(NotImplementedError):
        s3_seekable_obj.truncate()


def test_write(s3_seekable_obj):
    with pytest.raises(NotImplementedError):
        s3_seekable_obj.write(b"data")


def test_seek_set_negative_offset_warns_and_reads_from_zero(s3_client, s3_client_stub):
    # GIVEN an S3Object positioned at byte 5
    obj = S3Object(bucket="bucket", key="key", boto3_client=s3_client)
    obj.seek(5, io.SEEK_SET)
    s3_client_stub.add_response(
        "get_object",
        {"Body": PowertoolsStreamingBody(raw_stream=io.BytesIO(b"0123456789"), content_length=10)},
        {"Bucket": "bucket", "Key": "key", "Range": "bytes=0-"},
    )

    # WHEN seeking to a negative absolute position
    # THEN it warns, the position stops at 0 and the next read asks S3 for the object from the start
    with pytest.warns(PowertoolsUserWarning, match="Negative seek position -5 is treated as 0") as warning:
        assert obj.seek(-5, io.SEEK_SET) == 0
    assert warning[0].filename == __file__
    assert obj.read() == b"0123456789"
    s3_client_stub.assert_no_pending_responses()


def test_seek_cur_before_start_stops_at_zero(s3_client):
    # GIVEN an S3Object positioned at byte 10
    obj = S3Object(bucket="bucket", key="key", boto3_client=s3_client)
    obj.seek(10, io.SEEK_SET)

    # WHEN seeking backwards past the start of the object
    # THEN the position stops at 0, like a regular file
    assert obj.seek(-20, io.SEEK_CUR) == 0
    assert obj.tell() == 0


def test_seek_end_before_start_reads_from_zero(s3_client, s3_client_stub):
    # GIVEN a 10-byte object
    obj = S3Object(bucket="bucket", key="key", boto3_client=s3_client)
    s3_client_stub.add_response("head_object", {"ContentLength": 10})
    s3_client_stub.add_response(
        "get_object",
        {"Body": PowertoolsStreamingBody(raw_stream=io.BytesIO(b"0123456789"), content_length=10)},
        {"Bucket": "bucket", "Key": "key", "Range": "bytes=0-"},
    )

    # WHEN seeking further back from the end than the object is long
    # THEN the position stops at 0 and the next read asks S3 for the object from the start
    assert obj.seek(-20, io.SEEK_END) == 0
    assert obj.read() == b"0123456789"
    s3_client_stub.assert_no_pending_responses()
