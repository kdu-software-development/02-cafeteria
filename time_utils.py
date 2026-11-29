"""Consistent school time, including Windows without the optional tzdata wheel."""
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import config


def school_timezone():
    try:
        return ZoneInfo(config.TIMEZONE)
    except ZoneInfoNotFoundError:
        if config.TIMEZONE != 'Asia/Seoul':
            raise
        # All dates handled by this campus prototype use Korea's current UTC+9.
        return timezone(timedelta(hours=9), name='KST')


KST = school_timezone()
