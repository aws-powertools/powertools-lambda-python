from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

import boto3
from aws_cdk import App, CfnOutput, Environment, RemovalPolicy, Stack, Tags, aws_logs
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_elasticloadbalancingv2 as elbv2
from aws_cdk.aws_lambda import (
    Architecture,
    Code,
    Function,
    LayerVersion,
    Runtime,
    Tracing,
)
from botocore.exceptions import ClientError, WaiterError
from filelock import FileLock

from tests.e2e.utils.base import InfrastructureProvider
from tests.e2e.utils.constants import (
    CDK_OUT_PATH,
    PYTHON_RUNTIME_VERSION,
    SOURCE_CODE_ROOT_PATH,
)
from tests.e2e.utils.foundation import (
    DEFAULT_FOUNDATION_VERSION,
    FOUNDATION_VERSION_ENV,
    LISTENER_PORT_RANGE,
    Foundation,
    load_foundation,
)
from tests.e2e.utils.lambda_layer.powertools_layer import LocalLambdaPowertoolsLayer

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    import pytest


logger = logging.getLogger(__name__)

# The CDK app runs in a subprocess that imports the feature module again. The suffix that makes the stack name
# unique travels through this variable so pytest and CDK agree on the name before anything is deployed,
# and the teardown can target the right stack even when the deploy fails and no outputs file exists.
STACK_SUFFIX_ENV = "POWERTOOLS_E2E_STACK_SUFFIX"
STACK_DELETE_TIMEOUT_SECONDS = 300


class BaseInfrastructure(InfrastructureProvider):
    def __init__(self) -> None:
        self.feature_path = Path(sys.modules[self.__class__.__module__].__file__).parent  # absolute path to feature
        self.feature_name = self.feature_path.parts[-1].replace("_", "-")  # logger, tracer, event-handler, etc.
        self.stack_suffix = os.environ.get(STACK_SUFFIX_ENV) or f"{uuid4()}"
        self.stack_name = f"test{PYTHON_RUNTIME_VERSION}-{self.feature_name}-{self.stack_suffix}"
        self.stack_outputs: dict[str, str] = {}
        self._foundation: Foundation | None = None
        self._foundation_vpc: ec2.IVpc | None = None

        # NOTE: CDK stack account and region are tokens, we need to resolve earlier
        self.session = boto3.session.Session()
        self.cfn = self.session.client("cloudformation")
        self.account_id = self.session.client("sts").get_caller_identity()["Account"]
        self.region = self.session.region_name

        self.app = App()
        self.stack = Stack(self.app, self.stack_name, env=Environment(account=self.account_id, region=self.region))
        self._tag_resources()

        # NOTE: Introspect feature details to generate CDK App (_create_temp_cdk_app method), Synth and Deployment
        self._feature_infra_class_name = self.__class__.__name__
        self._feature_infra_module_path = self.feature_path / "infrastructure"
        self._feature_infra_file = self.feature_path / "infrastructure.py"
        self._handlers_dir = self.feature_path / "handlers"
        self._cdk_out_dir: Path = CDK_OUT_PATH / self.feature_name
        self._stack_outputs_file = f"{self._cdk_out_dir / 'stack_outputs.json'}"

        if not self._feature_infra_file.exists():
            raise FileNotFoundError(
                "You must have your infrastructure defined in 'tests/e2e/<feature>/infrastructure.py'.",
            )

    def create_lambda_functions(
        self,
        function_props: dict | None = None,
        architecture: Architecture = Architecture.X86_64,
    ) -> dict[str, Function]:
        """Create Lambda functions available under handlers_dir

        It creates CloudFormation Outputs for every function found in PascalCase. For example,
        {handlers_dir}/basic_handler.py creates `BasicHandler` and `BasicHandlerArn` outputs.


        Parameters
        ----------
        function_props: Optional[Dict]
            Dictionary representing CDK Lambda FunctionProps to override defaults

        architecture: Architecture
            Used to create Lambda Layer and functions in a different architecture. Defaults to x86_64.

        Returns
        -------
        output: Dict[str, Function]
            A dict with PascalCased function names and the corresponding CDK Function object

        Examples
        --------

        Creating Lambda functions available in the handlers directory

        ```python
        self.create_lambda_functions()
        ```

        Creating Lambda functions and override runtime to Python 3.14

        ```python
        from aws_cdk.aws_lambda import Runtime

        self.create_lambda_functions(function_props={"runtime": Runtime.PYTHON_3_13)
        ```
        """
        if not self._handlers_dir.exists():
            raise RuntimeError(f"Handlers dir '{self._handlers_dir}' must exist for functions to be created.")

        layer_build = LocalLambdaPowertoolsLayer(architecture=architecture).build()
        layer = LayerVersion(
            self.stack,
            "aws-lambda-powertools-e2e-test",
            layer_version_name="aws-lambda-powertools-e2e-test",
            compatible_runtimes=[
                Runtime.PYTHON_3_10,
                Runtime.PYTHON_3_11,
                Runtime.PYTHON_3_12,
                Runtime.PYTHON_3_13,
                Runtime.PYTHON_3_14,
                Runtime.PYTHON_3_15,
            ],
            compatible_architectures=[architecture],
            code=Code.from_asset(path=layer_build),
        )

        # NOTE: Agree on a convention if we need to support multi-file handlers
        # as we're simply taking any file under `handlers/` to be a Lambda function.
        handlers = list(self._handlers_dir.rglob("*.py"))
        source = Code.from_asset(f"{self._handlers_dir}")
        logger.debug(f"Creating functions for handlers: {handlers}")

        function_settings_override = function_props or {}
        output: dict[str, Function] = {}

        for fn in handlers:
            fn_name = fn.stem
            fn_name_pascal_case = fn_name.title().replace("_", "")  # basic_handler -> BasicHandler
            logger.debug(f"Creating function: {fn_name_pascal_case}")
            # The function writes to this group instead of creating its own, so there is exactly one group per
            # function, it is deleted with the stack, and CloudFormation never races Lambda for the same name.
            log_group = aws_logs.LogGroup(
                self.stack,
                id=f"{fn_name}-lg",
                retention=aws_logs.RetentionDays.ONE_DAY,
                removal_policy=RemovalPolicy.DESTROY,
            )

            function_settings = {
                "id": f"{fn_name}-lambda",
                "code": source,
                "handler": f"{fn_name}.lambda_handler",
                "tracing": Tracing.ACTIVE,
                "runtime": self._determine_runtime_version(),
                "layers": [layer],
                "architecture": architecture,
                "log_group": log_group,
                **function_settings_override,
            }

            function = Function(self.stack, **function_settings)

            # CFN Outputs only support hyphen hence pascal case
            self.add_cfn_output(name=fn_name_pascal_case, value=function.function_name, arn=function.function_arn)

            output[fn_name_pascal_case] = function

        return output

    def deploy(self) -> dict[str, str]:
        """Synthesize and deploy a CDK app, and return its stack outputs

        NOTE: It auto-generates a temporary CDK app to benefit from CDK CLI lookup features

        Returns
        -------
        Dict[str, str]
            CloudFormation Stack Outputs with output key and value
        """
        stack_file = self._create_temp_cdk_app()
        synth_command = f"npx cdk synth --app 'python {stack_file}' -o {self._cdk_out_dir}"
        deploy_command = (
            f"npx cdk deploy --app '{self._cdk_out_dir}' -O {self._stack_outputs_file} "
            "--require-approval=never --method=direct"
        )

        # CDK launches a background task, so we must wait
        env = {**os.environ, STACK_SUFFIX_ENV: self.stack_suffix}
        subprocess.check_output(synth_command, shell=True, env=env)
        subprocess.check_output(deploy_command, shell=True, env=env)
        return self._read_stack_output()

    def delete(self, timeout_seconds: int = STACK_DELETE_TIMEOUT_SECONDS) -> None:
        """Delete the CloudFormation stack and wait until it is gone.

        A stack that no longer exists counts as deleted. A deletion that fails, or that shows no progress within
        ``timeout_seconds``, raises ``RuntimeError`` naming the stack and the resources that failed, unless
        another exception is already propagating (a failed deploy or test), in which case the cleanup error
        is logged and the original exception is left untouched.

        A deletion that is still making progress at the deadline is slow, not stuck: a Lambda function in a VPC
        can take CloudFormation 15 to 20 minutes to delete while Lambda releases its network interfaces. That
        case is logged with the resources still deleting and the stack is left to finish on its own; the nightly
        cleanup reports it if it never does.
        """
        original_error = sys.exc_info()[1]
        try:
            self._delete_stack(timeout_seconds=timeout_seconds)
        except Exception as cleanup_error:
            if original_error is not None:
                logger.error(f"Cleanup of stack {self.stack_name} failed: {cleanup_error}")
                return
            raise

    def _delete_stack(self, timeout_seconds: int) -> None:
        logger.debug(f"Deleting stack: {self.stack_name}")
        try:
            self.cfn.delete_stack(StackName=self.stack_name)
        except ClientError as exc:
            if self._is_missing_stack_error(exc):
                logger.debug(f"Stack {self.stack_name} does not exist, nothing to delete")
                return
            raise

        delay = 15
        waiter = self.cfn.get_waiter("stack_delete_complete")
        try:
            waiter.wait(
                StackName=self.stack_name,
                WaiterConfig={"Delay": delay, "MaxAttempts": max(1, timeout_seconds // delay)},
            )
        except WaiterError as exc:
            failed, pending = self._resource_status_after_timeout()
            if pending and not failed:
                logger.warning(
                    f"Stack {self.stack_name} is still deleting after {timeout_seconds}s, leaving it to finish. "
                    f"Still deleting: {pending}",
                )
                return
            raise RuntimeError(
                f"Stack {self.stack_name} was not deleted within {timeout_seconds}s ({exc.kwargs.get('reason', exc)}). "
                f"Failed resources: {failed or 'none reported'}. Still deleting: {pending or 'none'}",
            ) from exc

    def _resource_status_after_timeout(self) -> tuple[list[str], list[str]]:
        """Resources that failed to delete, and resources still being deleted, from the latest event of each.

        The second list is what tells a slow deletion (a Lambda function in a VPC, a KMS key) from a stuck one.
        """
        try:
            events = self.cfn.describe_stack_events(StackName=self.stack_name).get("StackEvents", [])
        except ClientError as exc:
            if self._is_missing_stack_error(exc):
                return [], []
            raise

        failed: list[str] = []
        pending: list[str] = []
        seen: set[str] = set()
        for event in events:  # newest first
            logical_id = str(event.get("LogicalResourceId"))
            if logical_id in seen or event.get("ResourceType") == "AWS::CloudFormation::Stack":
                continue
            seen.add(logical_id)
            status = str(event.get("ResourceStatus", ""))
            if status.endswith("FAILED"):
                failed.append(f"{logical_id} ({event.get('ResourceType')}): {event.get('ResourceStatusReason', '')}")
            elif status.endswith("IN_PROGRESS"):
                pending.append(f"{logical_id} ({event.get('ResourceType')})")
        return failed, pending

    @staticmethod
    def _is_missing_stack_error(exc: ClientError) -> bool:
        error = exc.response.get("Error", {})
        return error.get("Code") == "ValidationError" and "does not exist" in error.get("Message", "")

    def _tag_resources(self) -> None:
        """Tag every resource so leftovers can be attributed to a project, runtime, feature and run."""
        tags = Tags.of(self.stack)
        tags.add("powertools:project", "aws-lambda-powertools-python-e2e")
        tags.add("powertools:runtime", PYTHON_RUNTIME_VERSION)
        tags.add("powertools:feature", self.feature_name)
        tags.add("powertools:run-id", os.environ.get("GITHUB_RUN_ID", self.stack_suffix))

    def _sync_stack_name(self, stack_output: dict):
        """Synchronize initial stack name with CDK final stack name

        When using `cdk synth` with context methods (`from_lookup`),
        CDK can initialize the Stack multiple times until it resolves
        the context.

        Parameters
        ----------
        stack_output : Dict
            CDK CloudFormation Outputs, where the key is the stack name
        """
        deployed_name = list(stack_output.keys())[0]
        if deployed_name != self.stack_name:
            logger.warning(f"CDK deployed stack {deployed_name} but pytest expected {self.stack_name}; adopting it")
            self.stack_name = deployed_name

    def _read_stack_output(self):
        content = Path(self._stack_outputs_file).read_text()
        outputs: dict = json.loads(content)
        self._sync_stack_name(stack_output=outputs)

        # discard stack_name and get outputs as dict
        self.stack_outputs = list(outputs.values())[0]
        return self.stack_outputs

    def _create_temp_cdk_app(self):
        """Autogenerate a CDK App with our Stack so that CDK CLI can deploy it

        This allows us to keep our BaseInfrastructure while supporting context lookups.
        """
        # cdk.out/tracer/cdk_app_V315.py
        temp_file = self._cdk_out_dir / f"cdk_app_{PYTHON_RUNTIME_VERSION}.py"

        if temp_file.exists():
            # no need to regenerate CDK app since it's just boilerplate
            return temp_file

        # Convert from POSIX path to Python module: tests.e2e.tracer.infrastructure
        infra_module = str(self._feature_infra_module_path.relative_to(SOURCE_CODE_ROOT_PATH)).replace(os.sep, ".")

        code = f"""
        from {infra_module} import {self._feature_infra_class_name}
        stack = {self._feature_infra_class_name}()
        stack.create_resources()
        stack.app.synth()
        """

        if not self._cdk_out_dir.is_dir():
            self._cdk_out_dir.mkdir(parents=True, exist_ok=True)

        with temp_file.open("w") as fd:
            fd.write(textwrap.dedent(code))

        # allow CDK to read/execute file for stack deployment
        temp_file.chmod(0o755)
        return temp_file

    def _determine_runtime_version(self) -> Runtime:
        """Determine Python runtime version based on the current Python interpreter"""
        version = sys.version_info
        if version.major == 3 and version.minor == 10:
            return Runtime.PYTHON_3_10
        elif version.major == 3 and version.minor == 11:
            return Runtime.PYTHON_3_11
        elif version.major == 3 and version.minor == 12:
            return Runtime.PYTHON_3_12
        elif version.major == 3 and version.minor == 13:
            return Runtime.PYTHON_3_13
        elif version.major == 3 and version.minor == 14:
            return Runtime.PYTHON_3_14
        elif version.major == 3 and version.minor == 15:
            # Use the runtime name until CDK provides PYTHON_3_15.
            return Runtime.PYTHON_3_15
        else:
            raise ValueError(f"Unsupported Python version: {version}")

    # --- foundation: resources deployed once per account and region, see tests/e2e/utils/foundation.py ----------

    @property
    def foundation(self) -> Foundation:
        """Network and shared services published in SSM by the foundation stack, read once per instance."""
        if self._foundation is None:
            version = os.environ.get(FOUNDATION_VERSION_ENV, DEFAULT_FOUNDATION_VERSION)
            self._foundation = load_foundation(self.session.client("ssm"), version=version)
        return self._foundation

    def foundation_vpc(self) -> ec2.IVpc:
        """The shared VPC, imported from its attributes so no lookup or context file is needed."""
        if self._foundation_vpc is None:
            f = self.foundation
            self._foundation_vpc = ec2.Vpc.from_vpc_attributes(
                self.stack,
                "FoundationVpc",
                vpc_id=f.vpc_id,
                availability_zones=list(f.availability_zones),
                private_subnet_ids=list(f.private_subnet_ids),
                public_subnet_ids=list(f.public_subnet_ids),
            )
        return self._foundation_vpc

    def foundation_lambda_security_group(self) -> ec2.ISecurityGroup:
        return ec2.SecurityGroup.from_security_group_id(
            self.stack,
            "FoundationLambdaSecurityGroup",
            self.foundation.lambda_security_group_id,
            allow_all_outbound=True,
        )

    def foundation_alb(self) -> elbv2.IApplicationLoadBalancer:
        """The shared ALB. Each runtime adds its own listeners on the ports from `runtime_port`."""
        f = self.foundation
        return elbv2.ApplicationLoadBalancer.from_application_load_balancer_attributes(
            self.stack,
            "FoundationAlb",
            load_balancer_arn=f.alb_arn,
            security_group_id=f.alb_security_group_id,
            load_balancer_dns_name=f.alb_dns_name,
            load_balancer_canonical_hosted_zone_id=f.alb_canonical_hosted_zone_id,
            security_group_allows_all_outbound=True,
            vpc=self.foundation_vpc(),
        )

    @staticmethod
    def runtime_port(index: int, minor: int | None = None) -> int:
        """A listener port unique to the running Python version: 3.10 owns 8100-8109, 3.15 owns 8150-8159.

        A new runtime needs no change here or in the foundation: the block follows the interpreter version and
        the foundation ALB accepts the whole LISTENER_PORT_RANGE.
        """
        if not 0 <= index < 10:
            raise ValueError("each runtime owns ten listener ports, index must be between 0 and 9")
        minor = sys.version_info.minor if minor is None else minor
        port = 8000 + minor * 10 + index
        low, high = LISTENER_PORT_RANGE
        if not low <= port <= high:
            raise ValueError(f"port {port} for Python 3.{minor} is outside the foundation ALB range {low}-{high}")
        return port

    def create_resources(self) -> None:
        """Create any necessary CDK resources. It'll be called before deploy

        Examples
        -------

        Creating a S3 bucket and export name and ARN

        ```python
        def created_resources(self):
            s3 = s3.Bucket(self.stack, "MyBucket")

            # This will create MyBucket and MyBucketArn CloudFormation Output
            self.add_cfn_output(name="MyBucket", value=s3.bucket_name, arn_value=bucket.bucket_arn)
        ```

        Creating Lambda functions available in the handlers directory

        ```python
        def created_resources(self):
            self.create_lambda_functions()
        ```
        """
        raise NotImplementedError()

    def add_cfn_output(self, name: str, value: str, arn: str = ""):
        """Create {Name} and optionally {Name}Arn CloudFormation Outputs.

        Parameters
        ----------
        name : str
            CloudFormation Output Key
        value : str
            CloudFormation Output Value
        arn : str
            CloudFormation Output Value for ARN
        """
        CfnOutput(self.stack, f"{name}", value=value)
        if arn:
            CfnOutput(self.stack, f"{name}Arn", value=arn)


def call_once(
    task: Callable,
    tmp_path_factory: pytest.TempPathFactory,
    worker_id: str,
    callback: Callable | None = None,
) -> Generator[object, None, None]:
    """Call function and serialize results once whether CPU parallelization is enabled or not

    Parameters
    ----------
    task : Callable
        Function to call once and JSON serialize result whether parallel test is enabled or not.
    tmp_path_factory : pytest.TempPathFactory
        pytest temporary path factory to discover shared tmp when multiple CPU processes are spun up
    worker_id : str
        pytest-xdist worker identification to detect whether parallelization is enabled
    callback : Callable
        Function to call when job is complete.

    Yields
    ------
    Generator[object, None, None]
        Callable output when called
    """

    try:
        if worker_id == "master":
            # no parallelization, call and return
            yield task()
        else:
            # tmp dir shared by all workers
            root_tmp_dir = tmp_path_factory.getbasetemp().parent
            cache = root_tmp_dir / f"{PYTHON_RUNTIME_VERSION}_cache.json"

            with FileLock(f"{cache}.lock"):
                # If cache exists, return task outputs back
                # otherwise it's the first run by the main worker
                # run and return task outputs for subsequent workers reuse
                if cache.is_file():
                    callable_result = json.loads(cache.read_text())
                else:
                    callable_result: dict = task()
                    cache.write_text(json.dumps(callable_result))
            yield callable_result
    finally:
        if callback is not None:
            callback()
