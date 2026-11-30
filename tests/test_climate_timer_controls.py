"""App-style controls for a car with one parking climate timer."""

from __future__ import annotations

import asyncio
import sys
from dataclasses import replace
from datetime import datetime, time as dt_time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from polestar_api.exceptions import ApiError
from polestar_api.models.common import Weekday
from polestar_api.models.parking_climate_timer import ParkingClimateTimer

from .test_unsupported_entities import FakeRegistry, _load

# A Monday, 11:46
NOW = datetime(2026, 11, 30, 11, 46)
STORED = ParkingClimateTimer(
    timer_id="timer-1", ready_at_hour=14, ready_at_minute=25, weekdays=(Weekday.SATURDAY,)
)


def _modules(monkeypatch):
    coordinator_module, _ = _load(monkeypatch, FakeRegistry())
    return coordinator_module, sys.modules[f"{coordinator_module.__package__}.utils"]


@pytest.mark.parametrize(("departure", "day"), [(dt_time(11, 50), Weekday.MONDAY), (dt_time(7, 0), Weekday.TUESDAY)])
def test_a_one_off_runs_the_next_time_the_clock_shows_it(monkeypatch, departure, day):
    _, utils = _modules(monkeypatch)

    timer = utils.edited_climate_timer(STORED, NOW, departure=departure)

    assert (timer.timer_id, timer.weekdays, timer.activated) == ("timer-1", (day,), False)


def test_turning_a_stale_one_off_on_moves_it_off_the_old_day(monkeypatch):
    _, utils = _modules(monkeypatch)

    timer = utils.edited_climate_timer(STORED, NOW, activated=True)

    assert (timer.activated, timer.weekdays) == (True, (Weekday.MONDAY,))


def test_a_first_timer_starts_switched_on(monkeypatch):
    _, utils = _modules(monkeypatch)

    timer = utils.edited_climate_timer(None, NOW, departure=dt_time(11, 50))

    assert (timer.index, timer.activated, timer.repeat, timer.weekdays) == (0, True, False, (Weekday.MONDAY,))


def test_days_can_be_added_and_removed_while_repeating(monkeypatch):
    _, utils = _modules(monkeypatch)
    repeating = utils.edited_climate_timer(STORED, NOW, repeat=True)
    assert repeating.weekdays == (Weekday.SATURDAY,)

    both = utils.edited_climate_timer(repeating, NOW, day=Weekday.MONDAY)
    assert both.weekdays == (Weekday.MONDAY, Weekday.SATURDAY)

    one = utils.edited_climate_timer(both, NOW, day=Weekday.SATURDAY, day_selected=False)
    assert one.weekdays == (Weekday.MONDAY,)


@pytest.mark.parametrize(
    ("timer", "changes", "message"),
    [
        (None, {"activated": True}, "departure time first"),
        (STORED, {"day": Weekday.MONDAY}, "repeat weekly"),
        (replace(STORED, repeat=True), {"day": Weekday.SATURDAY, "day_selected": False}, "at least one day"),
    ],
)
def test_impossible_changes_are_explained(monkeypatch, timer, changes, message):
    _, utils = _modules(monkeypatch)

    with pytest.raises(ValueError, match=message):
        utils.edited_climate_timer(timer, NOW, **changes)


def _coordinator(module, set_timer: AsyncMock, timers=(STORED,)):
    coordinator = module.PolestarCoordinator.__new__(module.PolestarCoordinator)
    coordinator.vehicle = SimpleNamespace(vin="TESTVIN", set_climate_timer=set_timer)
    coordinator.data = module.PolestarVehicleData(climate_timers=list(timers))
    coordinator._climate_timer_lock = asyncio.Lock()
    coordinator._pending_climate_timer = None
    coordinator._schedule_background_refresh = lambda *attrs: None
    coordinator.async_update_listeners = lambda: None
    return coordinator


@pytest.mark.asyncio
async def test_quick_successive_changes_build_on_each_other(monkeypatch):
    module, _ = _modules(monkeypatch)
    set_timer = AsyncMock(return_value=3)
    coordinator = _coordinator(module, set_timer, (replace(STORED, repeat=True),))

    await asyncio.gather(
        coordinator.async_edit_climate_timer(NOW, day=Weekday.MONDAY),
        coordinator.async_edit_climate_timer(NOW, day=Weekday.TUESDAY),
    )

    assert set_timer.call_args.args[0].weekdays == (Weekday.MONDAY, Weekday.TUESDAY, Weekday.SATURDAY)
    assert coordinator.climate_timer.weekdays == (Weekday.MONDAY, Weekday.TUESDAY, Weekday.SATURDAY)


@pytest.mark.asyncio
async def test_a_change_shows_until_the_server_reports_it(monkeypatch):
    module, _ = _modules(monkeypatch)
    coordinator = _coordinator(module, AsyncMock(return_value=3))

    await coordinator.async_edit_climate_timer(NOW, activated=True)
    assert coordinator.climate_timer.activated is True

    coordinator.data.climate_timers = [coordinator.climate_timer]
    assert coordinator.climate_timer.activated is True
    assert coordinator._pending_climate_timer is None


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [{"side_effect": ApiError("rejected")}, {"return_value": 0}])
async def test_a_failed_change_is_reported_and_not_shown(monkeypatch, reply):
    module, _ = _modules(monkeypatch)
    coordinator = _coordinator(module, AsyncMock(**reply))

    with pytest.raises(Exception, match="Set parking climate timer failed"):
        await coordinator.async_edit_climate_timer(NOW, activated=True)

    assert coordinator.climate_timer == STORED
