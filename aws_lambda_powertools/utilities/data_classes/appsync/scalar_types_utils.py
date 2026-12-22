import datetime as dt
import time
import uuid


def _formatted_time(now: dt.date, fmt: str, timezone_offset: float) -> str:
    """String formatted time with optional timezone offset

    Parameters
    ----------
    now : datetime.date
        Current datetime with zero timezone offset
    fmt : str
        Data format before adding timezone offset
    timezone_offset : float
        Timezone offset in hours, defaults to 0. Fractional hours are supported,
        e.g. 5.5 for UTC+05:30, and the offset is rounded to the nearest second.
    Returns
    -------
    str
        Returns string formatted time with optional timezone offset
    """
    # Shift the clock and build the suffix from the same whole-second offset, so the two always agree
    offset_seconds = round(timezone_offset * 3600)

    if offset_seconds != 0:
        now = now + dt.timedelta(seconds=offset_seconds)

    datetime_str = now.strftime(fmt)
    if fmt.endswith(".%f"):
        datetime_str = datetime_str[:-3]

    if timezone_offset == 0:
        postfix = "Z"
    else:
        # A zero offset has no sign, so an offset that rounds to zero is always "+00:00:00", never "-00:00:00"
        postfix = "+" if offset_seconds >= 0 else "-"
        hours, remainder = divmod(abs(offset_seconds), 3600)
        minutes, seconds = divmod(remainder, 60)
        postfix += f"{hours:02d}:{minutes:02d}:{seconds:02d}"

    return datetime_str + postfix


def make_id() -> str:
    """ID - A unique identifier for an object. This scalar is serialized like a String but isn't meant to be
    human-readable."""
    return str(uuid.uuid4())


def aws_date(timezone_offset: float = 0) -> str:
    """AWSDate - An extended ISO 8601 date string in the format YYYY-MM-DD.

    Parameters
    ----------
    timezone_offset : float
        Timezone offset in hours, defaults to 0. Fractional hours are supported,
        e.g. 5.5 for UTC+05:30

    Returns
    -------
    str
        Returns current time as AWSDate scalar string with optional timezone offset
    """
    return _formatted_time(dt.datetime.now(dt.timezone.utc), "%Y-%m-%d", timezone_offset)


def aws_time(timezone_offset: float = 0) -> str:
    """AWSTime - An extended ISO 8601 time string in the format hh:mm:ss.sss.

    Parameters
    ----------
    timezone_offset : float
        Timezone offset in hours, defaults to 0. Fractional hours are supported,
        e.g. 5.5 for UTC+05:30

    Returns
    -------
    str
        Returns current time as AWSTime scalar string with optional timezone offset
    """
    return _formatted_time(dt.datetime.now(dt.timezone.utc), "%H:%M:%S.%f", timezone_offset)


def aws_datetime(timezone_offset: float = 0) -> str:
    """AWSDateTime - An extended ISO 8601 date and time string in the format YYYY-MM-DDThh:mm:ss.sssZ.

    Parameters
    ----------
    timezone_offset : float
        Timezone offset in hours, defaults to 0. Fractional hours are supported,
        e.g. 5.5 for UTC+05:30

    Returns
    -------
    str
        Returns current time as AWSDateTime scalar string with optional timezone offset
    """
    return _formatted_time(dt.datetime.now(dt.timezone.utc), "%Y-%m-%dT%H:%M:%S.%f", timezone_offset)


def aws_timestamp() -> int:
    """AWSTimestamp - An integer value representing the number of seconds before or after 1970-01-01-T00:00Z."""
    return int(time.time())
