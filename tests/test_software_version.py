"""The installed version comes from MyCars, and a stale OTA record offers nothing."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from polestar_api.models.mycars import CarDetails, MyCarEntry
from polestar_api.models.ota import CarSoftwareInfo, SoftwareState

from .test_unsupported_entities import FakeRegistry, _load, _stub

STALE = CarSoftwareInfo(new_sw_version="4.2.11", state=SoftwareState.INSTALLATION_COMPLETED)
OFFERED = CarSoftwareInfo(new_sw_version="4.4.0", state=SoftwareState.DOWNLOAD_READY)


def _mycars(version: str | None) -> MyCarEntry | None:
    return None if version is None else MyCarEntry(details=CarDetails(installed_software_version=version))


@pytest.mark.parametrize(
    ("installed", "software", "expected"),
    [
        ("4.3.0", STALE, "4.3.0"),
        ("4.3.0", OFFERED, "4.3.0"),
        (None, STALE, "4.2.11"),
        (None, OFFERED, None),
        (None, None, None),
    ],
)
def test_installed_version(monkeypatch, installed, software, expected):
    module, _ = _load(monkeypatch, FakeRegistry())
    coordinator = module.PolestarCoordinator.__new__(module.PolestarCoordinator)
    coordinator._installed_version_cache = None

    coordinator._update_installed_version_cache(software, _mycars(installed))

    assert coordinator._installed_version_cache == expected


def _update_entity(monkeypatch, software, installed="4.3.0"):
    coordinator_module, _ = _load(monkeypatch, FakeRegistry())
    _stub(
        monkeypatch,
        "homeassistant.components.update",
        UpdateDeviceClass=SimpleNamespace(FIRMWARE="firmware"),
        UpdateEntity=type("UpdateEntity", (), {}),
        UpdateEntityDescription=lambda **kwargs: SimpleNamespace(**kwargs),
        UpdateEntityFeature=SimpleNamespace(INSTALL=1),
    )
    _stub(monkeypatch, "homeassistant.config_entries", ConfigEntry=object)
    _stub(monkeypatch, "homeassistant.helpers.entity_platform", AddEntitiesCallback=object)
    _stub(monkeypatch, "homeassistant.helpers.restore_state", RestoreEntity=type("RestoreEntity", (), {}))
    sys.modules["homeassistant.helpers"].device_registry = sys.modules["homeassistant.helpers.device_registry"]

    package = coordinator_module.__package__
    path = Path(__file__).parents[1] / "custom_components" / "polestar" / "update.py"
    spec = importlib.util.spec_from_file_location(f"{package}.update", path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, f"{package}.update", module)
    spec.loader.exec_module(module)

    coordinator = coordinator_module.PolestarCoordinator.__new__(coordinator_module.PolestarCoordinator)
    coordinator.vehicle = SimpleNamespace(vin="TESTVIN")
    coordinator._installed_version_cache = installed
    coordinator.data = coordinator_module.PolestarVehicleData(mycars=_mycars(installed), software=software)
    return module, module.PolestarOtaUpdate(coordinator)


@pytest.mark.parametrize(("software", "latest"), [(STALE, "4.3.0"), (OFFERED, "4.4.0"), (None, "4.3.0")])
def test_update_entity_offers_only_what_is_not_installed(monkeypatch, software, latest):
    _, entity = _update_entity(monkeypatch, software)

    assert (entity.installed_version, entity.latest_version) == ("4.3.0", latest)


def test_device_page_follows_a_new_version(monkeypatch):
    module, entity = _update_entity(monkeypatch, STALE)
    device = SimpleNamespace(id="device-1", sw_version="4.2.11")
    updates = []
    registry = SimpleNamespace(
        async_get=lambda device_id: device,
        async_update_device=lambda device_id, **changes: updates.append((device_id, changes)),
    )
    monkeypatch.setattr(module.dr, "async_get", lambda hass: registry, raising=False)
    entity.hass = None
    entity.device_entry = device

    entity._sync_device_version()

    assert updates == [("device-1", {"sw_version": "4.3.0"})]
