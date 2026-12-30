import subprocess
import sys


def test_batch_import_does_not_load_asyncio():
    # A new process, because the test run itself has already imported asyncio
    code = (
        "import sys; "
        "from aws_lambda_powertools.utilities.batch import BatchProcessor; "
        "assert 'asyncio' not in sys.modules"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False, timeout=60)

    assert result.returncode == 0, result.stderr
