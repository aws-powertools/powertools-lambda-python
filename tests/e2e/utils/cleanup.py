"""Delete E2E stacks and log groups that a run left behind.

Only stacks tagged ``powertools:project=aws-lambda-powertools-python-e2e`` are candidates, the foundation stack
(``powertools:role=foundation``) is never touched, and a stack has to be older than the configured age so a run
that is still deploying is left alone. Run it with ``--dry-run`` to see what it would delete.

Log groups outlive their stack in two ways and are cleaned by name and age instead. Lambda delivers logs a few
seconds late, so the last events of a deleted function recreate its managed log group after CloudFormation removed
it, without retention and outside the stack. And the functions CDK adds for bucket deployments and auto-delete
objects never get a managed log group at all. Every E2E stack name starts with ``testV3``, which gives the prefixes.
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

logger = logging.getLogger(__name__)

PROJECT_TAG = "powertools:project"
PROJECT_TAG_VALUE = "aws-lambda-powertools-python-e2e"
ROLE_TAG = "powertools:role"
FOUNDATION_ROLE = "foundation"
# a stack in one of these states is gone or going; everything else is a candidate
SKIPPED_STATUSES = frozenset({"DELETE_COMPLETE", "DELETE_IN_PROGRESS"})
DEFAULT_MAX_AGE_HOURS = 24
# managed log groups take the stack name; the ones Lambda creates itself take /aws/lambda/<function name>
LOG_GROUP_PREFIXES = ("testV3", "/aws/lambda/testV3")
DELETE_WAIT_DELAY_SECONDS = 15
DELETE_WAIT_MAX_ATTEMPTS = 60  # 15 minutes per stack


@dataclass(frozen=True)
class StaleStack:
    name: str
    status: str
    created_at: datetime
    runtime: str
    feature: str
    run_id: str


@dataclass(frozen=True)
class StaleLogGroup:
    name: str
    created_at: datetime


def _tags(stack: dict[str, Any]) -> dict[str, str]:
    return {tag["Key"]: tag["Value"] for tag in stack.get("Tags", [])}


def find_stale_stacks(cfn: Any, now: datetime, max_age_hours: int = DEFAULT_MAX_AGE_HOURS) -> list[StaleStack]:
    """List E2E stacks older than ``max_age_hours``, excluding the foundation and stacks already being deleted."""
    cutoff = now - timedelta(hours=max_age_hours)
    stale: list[StaleStack] = []
    for page in cfn.get_paginator("describe_stacks").paginate():
        for stack in page.get("Stacks", []):
            tags = _tags(stack)
            if tags.get(PROJECT_TAG) != PROJECT_TAG_VALUE or tags.get(ROLE_TAG) == FOUNDATION_ROLE:
                continue
            if stack.get("StackStatus") in SKIPPED_STATUSES:
                continue
            created_at: datetime = stack["CreationTime"]
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            if created_at > cutoff:
                continue
            stale.append(
                StaleStack(
                    name=stack["StackName"],
                    status=stack["StackStatus"],
                    created_at=created_at,
                    runtime=tags.get("powertools:runtime", "?"),
                    feature=tags.get("powertools:feature", "?"),
                    run_id=tags.get("powertools:run-id", "?"),
                ),
            )
    return sorted(stale, key=lambda s: s.created_at)


def delete_stacks(cfn: Any, stacks: Iterable[StaleStack], dry_run: bool = False) -> list[str]:
    """Delete each stack and wait for it to be gone. Returns the names that could not be deleted."""
    failed: list[str] = []
    for stack in stacks:
        age_hours = int((datetime.now(timezone.utc) - stack.created_at).total_seconds() // 3600)
        label = (
            f"{stack.name} ({stack.status}, {age_hours}h old, {stack.feature} on {stack.runtime}, run {stack.run_id})"
        )
        if dry_run:
            logger.info(f"Would delete {label}")
            continue
        logger.info(f"Deleting {label}")
        try:
            cfn.delete_stack(StackName=stack.name)
            cfn.get_waiter("stack_delete_complete").wait(
                StackName=stack.name,
                WaiterConfig={"Delay": DELETE_WAIT_DELAY_SECONDS, "MaxAttempts": DELETE_WAIT_MAX_ATTEMPTS},
            )
        except Exception as exc:  # one stack must not stop the others
            logger.error(f"Could not delete {stack.name}: {exc}")
            failed.append(stack.name)
    return failed


def find_stale_log_groups(
    logs: Any,
    now: datetime,
    max_age_hours: int = DEFAULT_MAX_AGE_HOURS,
) -> list[StaleLogGroup]:
    """List log groups left behind by E2E stacks, by name prefix, older than ``max_age_hours``."""
    cutoff = now - timedelta(hours=max_age_hours)
    stale: list[StaleLogGroup] = []
    for prefix in LOG_GROUP_PREFIXES:
        for page in logs.get_paginator("describe_log_groups").paginate(logGroupNamePrefix=prefix):
            for group in page.get("logGroups", []):
                created_at = datetime.fromtimestamp(group["creationTime"] / 1000, tz=timezone.utc)
                if created_at > cutoff:
                    continue
                stale.append(StaleLogGroup(name=group["logGroupName"], created_at=created_at))
    return sorted(stale, key=lambda g: g.created_at)


def delete_log_groups(logs: Any, groups: Iterable[StaleLogGroup], dry_run: bool = False) -> list[str]:
    """Delete each log group. Returns the names that could not be deleted."""
    failed: list[str] = []
    for group in groups:
        age_hours = int((datetime.now(timezone.utc) - group.created_at).total_seconds() // 3600)
        label = f"log group {group.name} ({age_hours}h old)"
        if dry_run:
            logger.info(f"Would delete {label}")
            continue
        logger.info(f"Deleting {label}")
        try:
            logs.delete_log_group(logGroupName=group.name)
        except Exception as exc:  # one log group must not stop the others
            logger.error(f"Could not delete {group.name}: {exc}")
            failed.append(group.name)
    return failed


def main(argv: Sequence[str] | None = None, cfn: Any | None = None, logs: Any | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-age-hours", type=int, default=DEFAULT_MAX_AGE_HOURS)
    parser.add_argument("--dry-run", action="store_true", help="list what would be deleted and exit")
    parser.add_argument("--region", default=None)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    if cfn is None or logs is None:
        import boto3

        cfn = cfn or boto3.client("cloudformation", region_name=args.region)
        logs = logs or boto3.client("logs", region_name=args.region)

    now = datetime.now(timezone.utc)
    stale = find_stale_stacks(cfn, now=now, max_age_hours=args.max_age_hours)
    logger.info(f"{len(stale)} stale E2E stack(s) older than {args.max_age_hours}h")
    failed = delete_stacks(cfn, stale, dry_run=args.dry_run)

    # after the stacks, so a log group that belonged to one of them is already gone and not deleted twice
    stale_groups = find_stale_log_groups(logs, now=now, max_age_hours=args.max_age_hours)
    logger.info(f"{len(stale_groups)} stale E2E log group(s) older than {args.max_age_hours}h")
    failed += delete_log_groups(logs, stale_groups, dry_run=args.dry_run)

    if failed:
        logger.error(f"{len(failed)} resource(s) could not be deleted: {', '.join(failed)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
