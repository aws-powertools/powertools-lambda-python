"""CDK app entry point for the E2E foundation.

POWERTOOLS_E2E_FOUNDATION_VERSION=v1 npx cdk deploy --app "python -m tests.e2e.foundation.app"
"""

from __future__ import annotations

import os

from aws_cdk import App, Environment

from tests.e2e.foundation.stack import FoundationStack
from tests.e2e.utils.foundation import DEFAULT_FOUNDATION_VERSION, FOUNDATION_VERSION_ENV

version = os.environ.get(FOUNDATION_VERSION_ENV, DEFAULT_FOUNDATION_VERSION)
app = App()
FoundationStack(
    app,
    f"powertools-e2e-foundation-{version}",
    version=version,
    env=Environment(account=os.environ.get("CDK_DEFAULT_ACCOUNT"), region=os.environ.get("CDK_DEFAULT_REGION")),
)
app.synth()
