from __future__ import annotations

import pytest

from aws_lambda_powertools.utilities.data_classes.alb_event import ALBEvent
from aws_lambda_powertools.utilities.data_classes.api_gateway_proxy_event import APIGatewayProxyEventV2
from aws_lambda_powertools.utilities.data_classes.common import CaseInsensitiveDict
from aws_lambda_powertools.utilities.data_classes.vpc_lattice import VPCLatticeEventV2


def test_case_insensitive_dict_init_with_kwargs():
    headers = CaseInsensitiveDict({"Content-Type": "application/json"}, X_Trace_Id="abc")

    assert headers == {"content-type": "application/json", "x_trace_id": "abc"}
    assert headers["x_trace_id"] == "abc"


def test_case_insensitive_dict_update_with_kwargs():
    headers = CaseInsensitiveDict({"Host": "example.com"})
    headers.update(ab="1", User_Agent="test")

    assert headers["AB"] == "1"
    assert headers["user_agent"] == "test"
    assert len(headers) == 3


def test_case_insensitive_dict_copy_keeps_case_insensitive_lookup():
    headers = CaseInsensitiveDict({"Content-Type": "application/json"})
    copied = headers.copy()

    assert isinstance(copied, CaseInsensitiveDict)
    assert copied.get("Content-Type") == "application/json"

    copied["X-Trace-Id"] = "abc"
    assert "x-trace-id" not in headers


def test_case_insensitive_dict_merge_operators():
    headers = CaseInsensitiveDict({"Content-Type": "application/json"})

    merged = headers | {"X-Trace-Id": "abc"}
    assert isinstance(merged, CaseInsensitiveDict)
    assert merged["x-trace-id"] == "abc"
    assert merged["CONTENT-TYPE"] == "application/json"

    merged = {"X-Trace-Id": "abc"} | headers
    assert isinstance(merged, CaseInsensitiveDict)
    assert merged["X-TRACE-ID"] == "abc"

    headers |= {"X-Trace-Id": "abc"}
    assert headers["x-trace-id"] == "abc"
    assert list(headers) == ["content-type", "x-trace-id"]


def test_case_insensitive_dict_merge_rejects_non_mapping():
    headers = CaseInsensitiveDict({"Content-Type": "application/json"})

    with pytest.raises(TypeError):
        headers | [("X-Trace-Id", "abc")]

    with pytest.raises(TypeError):
        [("X-Trace-Id", "abc")] | headers


def test_case_insensitive_dict_ne_matches_eq_semantics():
    headers = CaseInsensitiveDict({"Content-Type": "application/json"})

    assert headers == {"Content-Type": "application/json"}
    assert not headers != {"Content-Type": "application/json"}


@pytest.mark.parametrize(
    "event",
    [
        APIGatewayProxyEventV2({"queryStringParameters": {"status": "open,paid"}}),
        ALBEvent({"queryStringParameters": {"status": "open,paid"}}),
    ],
)
def test_multi_value_query_string_falls_back_to_resolved_single_value_parameters(event):
    assert event.get_multi_value_query_string_values("status") == ["open", "paid"]
    assert event.get_multi_value_query_string_values("missing", ["fallback"]) == ["fallback"]


def test_multi_value_query_string_prefers_multi_value_field_when_present():
    event = APIGatewayProxyEventV2(
        {
            "multiValueQueryStringParameters": {"status": ["open", "paid"]},
            "queryStringParameters": {"status": "stale"},
        }
    )
    assert event.get_multi_value_query_string_values("status") == ["open", "paid"]


def test_vpc_lattice_v2_multi_value_query_string_preserves_embedded_commas():
    event = VPCLatticeEventV2(
        {
            "queryStringParameters": {
                "QS1": ["Boston, MA", "Seattle, WA"],
                "single": ["one"],
            }
        }
    )

    assert event.get_multi_value_query_string_values("QS1") == ["Boston, MA", "Seattle, WA"]
    assert event.get_multi_value_query_string_values("missing", ["fallback"]) == ["fallback"]
