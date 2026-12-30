import csv
import io
from csv import DictReader
from typing import IO

from aws_lambda_powertools.utilities.streaming.transformations.base import BaseTransform


class _S3TextIOWrapper(io.TextIOWrapper):
    """Text wrapper that leaves the stream it reads from open when it is closed or collected.

    csv.DictReader does not close the stream it reads from, so this wrapper is finalized as soon as the
    reader is garbage collected. A plain io.TextIOWrapper closes the stream it wraps at that point, which
    would also close the S3Object the caller still holds. Detaching keeps the caller's stream usable, the
    same way gzip.GzipFile leaves the stream it reads from open.
    """

    def close(self) -> None:
        try:
            self.detach()
        except (NotImplementedError, OSError, ValueError):
            # The stream is read-only, so detaching may fail while flushing it. It is already left open.
            pass


class CsvTransform(BaseTransform):
    """
    CSV data transform.

    Returns a csv.DictReader that reads data from the input stream:
    https://docs.python.org/3/library/csv.html#csv.DictReader

    Example
    -------

        >>> from aws_lambda_powertools.utilities.streaming import S3Object
        >>> from aws_lambda_powertools.utilities.streaming.transformations import CsvTransform
        >>>
        >>> s3object = S3Object(bucket="bucket", key="key")
        >>> csv_reader = s3object.transform(CsvTransform())
        >>> for row in csv_reader:
        >>>   print(row)

    Since the underlying stream of bytes needs to be converted into a stream of characters (Iterator[str]),
    we wrap the input into an io.TextIOWrapper. This means you have control over the text encoding
    and line termination options.

        >>> from aws_lambda_powertools.utilities.streaming import S3Object
        >>> from aws_lambda_powertools.utilities.streaming.transformations import CsvTransform
        >>>
        >>> s3object = S3Object(bucket="bucket", key="key")
        >>> csv_reader = s3object.transform(CsvTransform(encoding="utf-8", newline="\\r\\n"))
        >>> for row in csv_reader:
        >>>   print(row)

    Additional options passed on the constructor, will be pased to the csv.DictReader constructor.

        >>> from aws_lambda_powertools.utilities.streaming import S3Object
        >>> from aws_lambda_powertools.utilities.streaming.transformations import CsvTransform
        >>>
        >>> s3object = S3Object(bucket="bucket", key="key")
        >>> csv_reader = s3object.transform(CsvTransform(dialect="excel"))
        >>> for row in csv_reader:
        >>>   print(row)
    """

    def transform(self, input_stream: IO[bytes]) -> DictReader:
        # Work on a copy: the same transform can be applied more than once (e.g. a reused instance, or when
        # S3Object re-creates its transformed stream), and each call must see the original options.
        options = dict(self.transform_options)
        encoding = options.pop("encoding", "utf-8")
        # csv expects newline="" so that line breaks inside quoted fields are kept as they are
        newline = options.pop("newline", "")

        # csv module needs an Iterator[str], so we wrap the underlying stream into a TextIO
        iterator = _S3TextIOWrapper(input_stream, encoding=encoding, newline=newline)
        return csv.DictReader(iterator, **options)
