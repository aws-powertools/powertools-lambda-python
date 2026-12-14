"""The E2E cleanup only removes tagged, stale, non-foundation stacks and E2E-prefixed, stale log groups, and keeps
going when one deletion fails."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from botocore.exceptions import WaiterError

from tests.e2e.utils import cleanup

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
PROJECT = {"Key": "powertools:project", "Value": "aws-lambda-powertools-python-e2e"}


def _stack(name, hours_old, status="CREATE_COMPLETE", tags=(PROJECT,), extra_tags=()):
    return {
        "StackName": name,
        "StackStatus": status,
        "CreationTime": NOW - timedelta(hours=hours_old),
        "Tags": [*tags, *extra_tags],
    }


def _cfn(stacks):
    cfn = MagicMock(name="cloudformation")
    cfn.get_paginator.return_value.paginate.return_value = [{"Stacks": stacks[:2]}, {"Stacks": stacks[2:]}]
    return cfn


def test_only_tagged_old_non_foundation_stacks_are_candidates():
    stacks = [
        _stack("old-e2e", 30, extra_tags=[{"Key": "powertools:feature", "Value": "logger"}]),
        _stack("fresh-e2e", 2),
        _stack("foundation", 500, extra_tags=[{"Key": "powertools:role", "Value": "foundation"}]),
        _stack("someone-elses", 500, tags=[{"Key": "team", "Value": "x"}]),
        _stack("untagged", 500, tags=[]),
        _stack("already-going", 40, status="DELETE_IN_PROGRESS"),
        _stack("rolled-back", 40, status="ROLLBACK_COMPLETE"),
    ]

    stale = cleanup.find_stale_stacks(_cfn(stacks), now=NOW, max_age_hours=24)

    # oldest first
    assert [s.name for s in stale] == ["rolled-back", "old-e2e"]
    assert stale[1].feature == "logger"


def test_naive_creation_time_is_treated_as_utc():
    stack = _stack("old", 30)
    stack["CreationTime"] = stack["CreationTime"].replace(tzinfo=None)

    assert [s.name for s in cleanup.find_stale_stacks(_cfn([stack]), now=NOW)] == ["old"]


def test_dry_run_deletes_nothing():
    cfn = _cfn([_stack("old", 30)])
    stale = cleanup.find_stale_stacks(cfn, now=NOW)

    failed = cleanup.delete_stacks(cfn, stale, dry_run=True)

    assert failed == []
    cfn.delete_stack.assert_not_called()


def test_delete_waits_for_each_stack_and_reports_the_ones_that_fail():
    cfn = _cfn([_stack("first", 30), _stack("second", 31), _stack("third", 32)])
    stale = cleanup.find_stale_stacks(cfn, now=NOW)
    waiter = cfn.get_waiter.return_value
    waiter.wait.side_effect = [
        None,
        WaiterError(name="stack_delete_complete", reason="Max attempts exceeded", last_response={}),
        None,
    ]

    failed = cleanup.delete_stacks(cfn, stale)

    assert [c.kwargs["StackName"] for c in cfn.delete_stack.call_args_list] == ["third", "second", "first"]
    assert failed == ["second"]
    assert waiter.wait.call_count == 3


def test_main_exit_code_reflects_failures():
    # main() measures age against the real clock, so build the stack relative to it
    old = _stack("old", 30)
    old["CreationTime"] = datetime.now(timezone.utc) - timedelta(hours=30)
    cfn = _cfn([old])
    cfn.get_waiter.return_value.wait.side_effect = WaiterError(name="x", reason="timeout", last_response={})

    assert cleanup.main(["--max-age-hours", "24"], cfn=cfn, logs=_logs([])) == 1
    assert cleanup.main(["--dry-run"], cfn=_cfn([dict(old)]), logs=_logs([])) == 0


# --- log groups ------------------------------------------------------------------------------------------------------


def _group(name, hours_old):
    return {"logGroupName": name, "creationTime": int((NOW - timedelta(hours=hours_old)).timestamp() * 1000)}


def _logs(groups):
    """CloudWatch Logs client whose describe_log_groups honours the name prefix it was asked for."""
    logs = MagicMock(name="logs")
    logs.get_paginator.return_value.paginate.side_effect = lambda logGroupNamePrefix: [
        {"logGroups": [g for g in groups if g["logGroupName"].startswith(logGroupNamePrefix)]},
    ]
    return logs


def test_only_e2e_prefixed_old_log_groups_are_candidates():
    logs = _logs(
        [
            _group("testV312-data-masking-f0b9910b-basichandlerlg579CF0A1-7ps4HFQE5ogD", 30),
            _group("/aws/lambda/testV315-streaming-7c24b3-CustomS3AutoDeleteObject-XqQKvsVpNVX6", 48),
            _group("testV314-logger-fresh-basichandlerlg-abc", 1),  # a run may still be using it
            _group("/aws/lambda/some-other-function", 100),  # not ours
            _group("powertools-e2e-foundation-v1-something", 100),  # not ours either
        ],
    )

    stale = cleanup.find_stale_log_groups(logs, now=NOW, max_age_hours=24)

    assert [g.name for g in stale] == [
        "/aws/lambda/testV315-streaming-7c24b3-CustomS3AutoDeleteObject-XqQKvsVpNVX6",
        "testV312-data-masking-f0b9910b-basichandlerlg579CF0A1-7ps4HFQE5ogD",
    ]
    prefixes = [call.kwargs["logGroupNamePrefix"] for call in logs.get_paginator.return_value.paginate.call_args_list]
    assert prefixes == ["testV3", "/aws/lambda/testV3"]


def test_log_group_dry_run_deletes_nothing():
    logs = _logs([])
    groups = [cleanup.StaleLogGroup(name="testV310-x", created_at=NOW - timedelta(hours=30))]

    assert cleanup.delete_log_groups(logs, groups, dry_run=True) == []
    logs.delete_log_group.assert_not_called()


def test_log_group_deletion_reports_failures_and_keeps_going():
    logs = _logs([])
    logs.delete_log_group.side_effect = [Exception("boom"), None]
    groups = [
        cleanup.StaleLogGroup(name="testV310-a", created_at=NOW - timedelta(hours=30)),
        cleanup.StaleLogGroup(name="testV310-b", created_at=NOW - timedelta(hours=30)),
    ]

    assert cleanup.delete_log_groups(logs, groups) == ["testV310-a"]
    assert logs.delete_log_group.call_count == 2


def test_main_deletes_log_groups_after_stacks_and_counts_their_failures():
    old = _group("testV310-leftover", 30)
    old["creationTime"] = int((datetime.now(timezone.utc) - timedelta(hours=30)).timestamp() * 1000)
    logs = _logs([old])
    logs.delete_log_group.side_effect = Exception("boom")

    assert cleanup.main([], cfn=_cfn([]), logs=logs) == 1
    assert cleanup.main(["--dry-run"], cfn=_cfn([]), logs=_logs([dict(old)])) == 0
