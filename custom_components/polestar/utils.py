"""Utility helpers for the Polestar integration."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, time as dt_time, timedelta
from enum import IntEnum
from typing import Any

from homeassistant.util import dt as dt_util

from polestar_api.models.charge_location import ChargeLocation
from polestar_api.models.common import Timestamp, Weekday
from polestar_api.models.ota import SoftwareState
from polestar_api.models.parking_climate_timer import ParkingClimateTimer


_EXCLUDED_ENUM_NAMES = {"UNSPECIFIED", "UNDEFINED", "UNKNOWN"}


def enum_name(value: IntEnum | None, *, allow_unspecified: bool = False) -> str | None:
    """Convert an enum value to a Home Assistant friendly option."""
    if value is None:
        return None
    name = getattr(value, "name", None)
    if not name:
        return None
    if not allow_unspecified and name in _EXCLUDED_ENUM_NAMES:
        return None
    return name.lower()


def enum_options(enum_cls: type[IntEnum], *, exclude_unspecified: bool = True) -> list[str]:
    """Return HA-friendly options for an enum class."""
    options: list[str] = []
    for member in enum_cls:
        if exclude_unspecified and member.name in {"UNSPECIFIED", "UNDEFINED", "UNKNOWN"}:
            continue
        options.append(member.name.lower())
    return options


def time_to_minutes(value: dt_time) -> int:
    """Convert a time object to minutes after midnight."""
    return (value.hour * 60) + value.minute


def minutes_to_time(minutes: int) -> dt_time:
    """Convert minutes after midnight to a time object."""
    total = minutes % (24 * 60)
    return dt_time(hour=total // 60, minute=total % 60)


def local_utc_offset_minutes() -> int:
    """Return the current Home Assistant timezone offset in minutes."""
    now = dt_util.now()
    offset = now.utcoffset()
    if offset is None:
        return 0
    return int(offset.total_seconds() // 60)


def timestamp_to_iso(value: Timestamp | None) -> str | None:
    """Convert a protobuf timestamp to an ISO timestamp string."""
    if value is None:
        return None
    dt_value = datetime.fromtimestamp(value.seconds + (value.nanos / 1_000_000_000), tz=dt_util.UTC)
    return dt_value.isoformat()


def installed_software_version(data: Any) -> str | None:
    """The version on the car; the OTA record counts only once its install has completed."""
    if data.installed_software_version:
        return data.installed_software_version
    software = data.software
    if software is not None and software.state == SoftwareState.INSTALLATION_COMPLETED:
        return software.new_sw_version or None
    return None


def serialize_weekdays(days: tuple[Weekday, ...]) -> list[str]:
    """Serialize weekdays as lowercase names."""
    return [day.name.lower() for day in days]


def serialize_parking_climate_timer(timer: ParkingClimateTimer) -> dict[str, Any]:
    """Serialize a parking climate timer for entity attributes."""
    return {
        "timer_id": timer.timer_id,
        "index": timer.index,
        "ready_at": f"{timer.ready_at_hour:02d}:{timer.ready_at_minute:02d}",
        "activated": timer.activated,
        "repeat": timer.repeat,
        "weekdays": serialize_weekdays(timer.weekdays),
    }


def serialize_charge_location(location: ChargeLocation) -> dict[str, Any]:
    """Serialize a charge location for entity attributes."""
    return {
        "location_id": location.location_id,
        "alias": location.location_alias,
        "latitude": location.latitude,
        "longitude": location.longitude,
        "amp_limit": location.amp_limit,
        "minimum_soc": location.minimum_soc,
        "optimised_charging_enabled": location.is_optimised_charging_enabled,
        "bidirectional_charging_enabled": location.is_bidirectional_charging_enabled,
        "optimised_charging_type": enum_name(location.available_optimised_charging),
        "location_type": enum_name(location.location_type),
        "charge_timers": [
            {
                "id": timer.id,
                "activated": timer.activated,
                "start": f"{timer.start_hour:02d}:{timer.start_minute:02d}",
                "stop": f"{timer.stop_hour:02d}:{timer.stop_minute:02d}",
                "weekdays": serialize_weekdays(timer.active_days),
            }
            for timer in location.charge_timers
        ],
        "departure_times": [
            {
                "id": departure.id,
                "activated": departure.activated,
                "time": f"{departure.hour:02d}:{departure.minute:02d}",
                "weekdays": serialize_weekdays(departure.active_days),
            }
            for departure in location.departure_times
        ],
    }


def normalise_steering_wheel_option(option: str) -> str:
    """On a car with one steering wheel heat level, any heated level runs as level3."""
    return "level3" if option in ("level1", "level2") else option


def climate_end_time(climate) -> float | None:
    """When the running climate ends (seconds since the epoch), or ``None`` if it is not running."""
    if climate is None or not climate.is_active or not climate.ending_at:
        return None
    return float(climate.ending_at)


def climate_minutes_remaining(climate, now: float) -> int | None:
    """Minutes left of a running climate, counted from its end time when the car reports one.

    The car's own "runtime left" stays at the full duration while the climate runs.
    """
    if climate is None:
        return None
    end = climate_end_time(climate)
    if end is not None:
        return max(0, -int((now - end) // 60))
    return climate.time_remaining


def next_weekday_at(now: datetime, hour: int, minute: int) -> Weekday:
    """The day the clock next shows this time."""
    day = now.date() if (hour, minute) > (now.hour, now.minute) else now.date() + timedelta(days=1)
    return Weekday(day.weekday() + 1)


def edited_climate_timer(
    timer: ParkingClimateTimer | None,
    now: datetime,
    *,
    departure: dt_time | None = None,
    activated: bool | None = None,
    repeat: bool | None = None,
    day: Weekday | None = None,
    day_selected: bool = True,
) -> ParkingClimateTimer:
    """Apply one change made with the app-style controls.

    Raises ValueError, with a message for the user, if the change is not possible.
    A one-off timer is always set to the next time the clock shows its departure time.
    """
    if timer is None:
        if departure is None:
            raise ValueError("Set the parking climate timer departure time first")
        timer = ParkingClimateTimer(activated=True)
    if departure is not None:
        timer = replace(timer, ready_at_hour=departure.hour, ready_at_minute=departure.minute)
    if activated is not None:
        timer = replace(timer, activated=activated)
    if repeat is not None:
        timer = replace(timer, repeat=repeat)

    days = {item for item in timer.weekdays if item != Weekday.UNSPECIFIED}
    if day is not None:
        if not timer.repeat:
            raise ValueError("Turn on repeat weekly before choosing days")
        days = days | {day} if day_selected else days - {day}
        if not days:
            raise ValueError("Choose at least one day, or turn off repeat weekly")
    if not timer.repeat or not days:
        days = {next_weekday_at(now, timer.ready_at_hour, timer.ready_at_minute)}
    return replace(timer, weekdays=tuple(sorted(days)))


def same_climate_timer(first: ParkingClimateTimer, second: ParkingClimateTimer) -> bool:
    """Whether two timers schedule the same thing, ignoring the id the server assigns."""

    def schedule(timer: ParkingClimateTimer) -> tuple:
        return (
            timer.index,
            timer.ready_at_hour,
            timer.ready_at_minute,
            timer.activated,
            timer.repeat,
            frozenset(timer.weekdays),
        )

    return schedule(first) == schedule(second)


def state_icon(is_on: bool | None, icon_on: str | None, icon_off: str | None, default: str | None) -> str | None:
    """Icon that follows a binary state; an unknown state shows the "off" icon."""
    if icon_on is None and icon_off is None:
        return default
    return icon_on if is_on else icon_off
