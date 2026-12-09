# ruff: noqa: FA100
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class TumblingWindowModel(BaseModel):
    start: datetime = Field(
        description="The time the tumbling window started, in ISO-8601 format.",
        examples=["2020-12-09T07:04:00Z"],
    )
    end: datetime = Field(
        description="The time the tumbling window ends, in ISO-8601 format.",
        examples=["2020-12-09T07:06:00Z"],
    )


class TumblingWindowEventModel(BaseModel):
    window: TumblingWindowModel | None = Field(
        default=None,
        description="The tumbling window for this invocation, when tumbling windows are enabled.",
        examples=[{"start": "2020-12-09T07:04:00Z", "end": "2020-12-09T07:06:00Z"}],
    )
    state: dict[str, Any] | None = Field(
        default=None,
        description="The state from previous invocations of the tumbling window.",
        examples=[{"1": 282, "2": 715}],
    )
    shardId: str | None = Field(
        default=None,
        description="The shard ID of the stream shard that contains the records.",
        examples=["shardId-000000000006"],
    )
    eventSourceARN: str | None = Field(
        default=None,
        description="The Amazon Resource Name (ARN) of the stream that generated the event.",
        examples=["arn:aws:kinesis:us-east-1:123456789012:stream/lambda-stream"],
    )
    isFinalInvokeForWindow: bool | None = Field(
        default=None,
        description="Whether this is the final invoke for the tumbling window.",
        examples=[False],
    )
    isWindowTerminatedEarly: bool | None = Field(
        default=None,
        description="Whether the tumbling window was terminated early.",
        examples=[False],
    )
