"""The "Override charge schedule" switch follows the car's charge override, and pauses the schedule."""

from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from polestar_api.codec import decode, encode_int32
from polestar_api.models.charging import (
    BatteryChargeTimer,
    ChargeOverride,
    ChargeOverrideReplyStatus,
    ChargeTimerResponse,
    OverrideChargeTimerAction,
    OverrideChargeTimerState,
)
from polestar_api.models.common import ResponseStatusCode
from polestar_api.services.charge_now import ChargeNowServiceClient
from .test_unsupported_entities import FakeRegistry, _load, _stub

ACTIVE = ChargeOverride(state=OverrideChargeTimerState.ACTIVE)
INACTIVE = ChargeOverride(state=OverrideChargeTimerState.NOT_ACTIVE)


def _client(monkeypatch, messages: list[bytes]):
    calls = []

    async def unary_stream(channel, method, request, **kwargs):
        calls.append((method, request))
        for message in messages:
            yield message

    monkeypatch.setattr("polestar_api.services.charge_now.grpc_call.unary_stream", unary_stream)
    connection = SimpleNamespace(
        backend=SimpleNamespace(charge_now_svc="/svc"), channel=object(), get_metadata=AsyncMock(return_value={})
    )
    return ChargeNowServiceClient(connection, "TESTVIN"), calls


@pytest.mark.asyncio
async def test_override_state_is_read_from_the_stream(monkeypatch):
    reply = encode_int32(1, 1) + encode_int32(2, 2) + encode_int32(3, 3)
    client, calls = _client(monkeypatch, [reply])

    override = await client.get()

    assert override.action == OverrideChargeTimerAction.RESUME_SCHEDULE
    assert override.state == OverrideChargeTimerState.ACTIVE
    assert override.is_overridden is True
    method, request = calls[0]
    assert method == "/svc/GetEnabledOverrideChargeTimerActionStream"
    assert decode(decode(request)[1])[2] == b"TESTVIN"


@pytest.mark.asyncio
async def test_a_silent_stream_reads_as_no_data(monkeypatch):
    client, _ = _client(monkeypatch, [])

    assert await client.get() is None


@pytest.mark.parametrize(
    ("action", "state", "expected"),
    [
        (OverrideChargeTimerAction.RESUME_SCHEDULE, OverrideChargeTimerState.ACTIVE_PENDING, True),
        (OverrideChargeTimerAction.CHARGE_NOW, OverrideChargeTimerState.NOT_ACTIVE, False),
        (OverrideChargeTimerAction.RESUME_SCHEDULE, OverrideChargeTimerState.NOT_ACTIVE_PENDING, False),
        (OverrideChargeTimerAction.RESUME_SCHEDULE, OverrideChargeTimerState.UNSPECIFIED, True),
        (OverrideChargeTimerAction.CHARGE_NOW, OverrideChargeTimerState.UNSPECIFIED, False),
        (OverrideChargeTimerAction.NOT_APPLICABLE, OverrideChargeTimerState.UNSPECIFIED, None),
    ],
)
def test_is_overridden(action, state, expected):
    assert ChargeOverride(action=action, state=state).is_overridden is expected


@pytest.mark.asyncio
async def test_the_reply_status_is_kept(monkeypatch):
    client, _ = _client(monkeypatch, [])
    monkeypatch.setattr(
        "polestar_api.services.charge_now.grpc_call.unary_unary", AsyncMock(return_value=encode_int32(1, 2))
    )

    assert await client.stop() == ResponseStatusCode.ERROR
    assert client.last_reply_status == ChargeOverrideReplyStatus.VALIDATION_ERROR


def _coordinator(module, vehicle, override=None, timer=None):
    coordinator = module.PolestarCoordinator.__new__(module.PolestarCoordinator)
    coordinator.vehicle = vehicle
    coordinator._unsupported_commands = set()
    coordinator._schedule_background_refresh = lambda *attrs: None
    coordinator.data = module.PolestarVehicleData(charge_override=override, charge_timer=timer)
    return coordinator


@pytest.mark.asyncio
async def test_a_refused_resume_says_why(monkeypatch):
    coordinator_module, _ = _load(monkeypatch, FakeRegistry())
    vehicle = SimpleNamespace(
        stop_charging=AsyncMock(return_value=ResponseStatusCode.ERROR),
        last_charge_override_status=ChargeOverrideReplyStatus.VALIDATION_ERROR,
    )
    coordinator = _coordinator(coordinator_module, vehicle)

    with pytest.raises(Exception, match="Resume schedule failed: Polestar replied VALIDATION_ERROR.*overridden"):
        await coordinator.async_stop_charging()


@pytest.mark.asyncio
@pytest.mark.parametrize("still_overridden", [True, False])
async def test_the_schedule_cannot_be_edited_while_paused(monkeypatch, still_overridden):
    coordinator_module, _ = _load(monkeypatch, FakeRegistry())
    vehicle = SimpleNamespace(
        set_charge_timer=AsyncMock(return_value=ChargeTimerResponse(response_status=None)),
    )
    coordinator = _coordinator(coordinator_module, vehicle, ACTIVE, ChargeTimerResponse(timer=BatteryChargeTimer()))

    async def refresh(*attrs):
        assert attrs == ("charge_override",)
        coordinator.data.charge_override = ACTIVE if still_overridden else INACTIVE

    coordinator.async_request_attrs_refresh = refresh

    if still_overridden:
        with pytest.raises(Exception, match="paused"):
            await coordinator.async_set_charge_timer(activated=True)
        vehicle.set_charge_timer.assert_not_called()
    else:
        await coordinator.async_set_charge_timer(activated=True)
        vehicle.set_charge_timer.assert_called_once()


def _load_switch(monkeypatch):
    coordinator_module, _ = _load(monkeypatch, FakeRegistry())

    @dataclass(frozen=True, kw_only=True)
    class Description:
        key: str = ""
        name: str = ""
        icon: str | None = None
        entity_category: str | None = None

    _stub(monkeypatch, "homeassistant.components.switch", SwitchEntity=object, SwitchEntityDescription=Description)
    _stub(monkeypatch, "homeassistant.config_entries", ConfigEntry=object)
    _stub(monkeypatch, "homeassistant.helpers.entity", EntityCategory=SimpleNamespace(CONFIG="config"))
    _stub(monkeypatch, "homeassistant.helpers.entity_platform", AddEntitiesCallback=object)

    package = coordinator_module.__package__
    path = Path(__file__).parents[1] / "custom_components" / "polestar" / "switch.py"
    spec = importlib.util.spec_from_file_location(f"{package}.switch", path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, f"{package}.switch", module)
    spec.loader.exec_module(module)
    return coordinator_module, module


def _switch(modules, key: str, override: ChargeOverride | None):
    coordinator_module, switch_module = modules
    timer = ChargeTimerResponse(timer=BatteryChargeTimer(activated=True))
    coordinator = _coordinator(coordinator_module, SimpleNamespace(vin="TESTVIN"), override, timer)
    description = next(item for item in switch_module.SWITCHES if item.key == key)
    return switch_module.PolestarSwitch(coordinator, description)


@pytest.mark.parametrize(("override", "expected"), [(ACTIVE, True), (INACTIVE, False), (None, None)])
def test_override_switch_follows_the_override_not_charging(monkeypatch, override, expected):
    switch = _switch(_load_switch(monkeypatch), "charging", override)

    assert switch.name == "Override charge schedule"
    assert switch.is_on is expected


def test_charge_timer_shows_paused_while_overridden(monkeypatch):
    modules = _load_switch(monkeypatch)

    paused = _switch(modules, "charge_timer", ACTIVE)
    running = _switch(modules, "charge_timer", INACTIVE)

    assert (paused.name, paused.is_on, paused.extra_state_attributes) == ("Charge schedule (paused)", False, {"paused": True})
    assert (running.name, running.is_on, running.extra_state_attributes) == ("Charge schedule", True, {"paused": False})


@pytest.mark.parametrize("override", [ACTIVE, INACTIVE])
def test_paused_is_kept_out_of_the_entity_id(monkeypatch, override):
    switch = _switch(_load_switch(monkeypatch), "charge_timer", override)

    assert switch.suggested_object_id == "Charge schedule"
