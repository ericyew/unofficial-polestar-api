"""Charging models — target SoC, amp limit, charge timer, charge now, stop/resume."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

from ..wire import ProtoMessage
from .common import ResponseStatus


# -- Target SoC --


class ChargeTargetLevelSettingType(IntEnum):
    UNSPECIFIED = 0
    DAILY = 1
    LONG_TRIP = 2
    CUSTOM = 3


@dataclass(frozen=True)
class SetTargetSocRequest(ProtoMessage, schema={
    1: "target_level",
    2: "setting_type",
}):
    target_level: int = 0
    setting_type: ChargeTargetLevelSettingType = ChargeTargetLevelSettingType.UNSPECIFIED


@dataclass(frozen=True)
class TargetSocResponse(ProtoMessage, schema={
    1: "response_status",
    2: "target_level",
}):
    response_status: ResponseStatus | None = None
    target_level: int = 0
    # The car's active mode, populated from GetTargetSoc (not on the wire here).
    setting_type: ChargeTargetLevelSettingType = ChargeTargetLevelSettingType.UNSPECIFIED


# -- Amp Limit --


@dataclass(frozen=True)
class SetAmpLimitRequest(ProtoMessage, schema={1: "amperage_limit"}):
    amperage_limit: int = 0


@dataclass(frozen=True)
class AmpLimitResponse(ProtoMessage, schema={
    1: "response_status",
    2: "amperage_limit",
}):
    response_status: ResponseStatus | None = None
    amperage_limit: int = 0


# -- Charge Timer --


@dataclass(frozen=True)
class TimeZoneOffset(ProtoMessage, schema={1: "offset_minutes"}):
    """chronos common.v1.TimeZone — UTC offset in minutes."""
    offset_minutes: int = 0


@dataclass(frozen=True)
class DailyTime(ProtoMessage, schema={1: "hour", 2: "minute", 3: "time_zone"}):
    """chronos common.v1.DailyTime — a wall-clock time with timezone."""
    hour: int = 0
    minute: int = 0
    time_zone: TimeZoneOffset | None = None


@dataclass(frozen=True)
class BatteryChargeTimer(ProtoMessage, schema={
    1: "start",
    2: "stop",
    3: "activated",
}):
    # v2 globalchargetimer.GlobalChargeTimer: start/stop are DailyTime messages
    # (field 4 is server-side metadata, not sent here).
    start: DailyTime | None = None
    stop: DailyTime | None = None
    activated: bool = False


@dataclass(frozen=True)
class SetChargeTimerRequest(ProtoMessage, schema={1: "timer"}):
    timer: BatteryChargeTimer | None = None


@dataclass(frozen=True)
class ChargeTimerResponse(ProtoMessage, schema={
    1: "response_status",
    2: "timer",
}):
    response_status: ResponseStatus | None = None
    timer: BatteryChargeTimer | None = None


# -- Charge Now --


class ChargeNowOptions(IntEnum):
    UNSPECIFIED = 0
    CHARGE_NOW = 1
    OVERRIDE = 2
    NOT_APPLICABLE = 3


@dataclass(frozen=True)
class ChargeNowRequest(ProtoMessage, schema={1: "charge_now"}):
    charge_now: bool = False


@dataclass(frozen=True)
class ChargeNowResponse(ProtoMessage, schema={1: "response_status"}):
    response_status: ResponseStatus | None = None


# -- Charge schedule override --


class ChargeOverrideReplyStatus(IntEnum):
    """Reply status of the charge-now calls (not the same numbering as ResponseStatusCode)."""

    UNKNOWN_ERROR = 0
    SUCCESS = 1
    VALIDATION_ERROR = 2
    INTERNAL_ERROR = 3
    NOT_FOUND = 4


class OverrideChargeTimerAction(IntEnum):
    """The button the official app offers."""

    UNSPECIFIED = 0
    CHARGE_NOW = 1
    RESUME_SCHEDULE = 2
    NOT_APPLICABLE = 3


class OverrideChargeTimerState(IntEnum):
    UNSPECIFIED = 0
    NOT_ACTIVE = 1
    ACTIVE_PENDING = 2
    ACTIVE = 3
    NOT_ACTIVE_PENDING = 4


@dataclass(frozen=True)
class ChargeOverride(ProtoMessage, schema={1: "status", 2: "action", 3: "state", 4: "updated_at"}):
    """Whether the charge schedule is currently overridden ("charge now")."""

    status: ChargeOverrideReplyStatus = ChargeOverrideReplyStatus.UNKNOWN_ERROR
    action: OverrideChargeTimerAction = OverrideChargeTimerAction.UNSPECIFIED
    state: OverrideChargeTimerState = OverrideChargeTimerState.UNSPECIFIED
    updated_at: int = 0

    @property
    def is_overridden(self) -> bool | None:
        """True while overridden (or about to be), None when the car does not say."""
        if self.state in (OverrideChargeTimerState.ACTIVE, OverrideChargeTimerState.ACTIVE_PENDING):
            return True
        if self.state in (OverrideChargeTimerState.NOT_ACTIVE, OverrideChargeTimerState.NOT_ACTIVE_PENDING):
            return False
        if self.action == OverrideChargeTimerAction.RESUME_SCHEDULE:
            return True
        if self.action == OverrideChargeTimerAction.CHARGE_NOW:
            return False
        return None


# -- Stop / Resume Charging --


class StopResumeChargingCommand(IntEnum):
    UNSPECIFIED = 0
    STOP_CHARGING = 1
    RESUME_CHARGING = 2


@dataclass(frozen=True)
class StopResumeChargingRequest(ProtoMessage, schema={1: "command"}):
    command: StopResumeChargingCommand = StopResumeChargingCommand.UNSPECIFIED


@dataclass(frozen=True)
class StopResumeChargingResponse(ProtoMessage, schema={1: "response_status"}):
    response_status: ResponseStatus | None = None
