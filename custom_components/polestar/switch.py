"""Switch platform for Polestar integration."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from polestar_api.models.common import Weekday

from .const import DOMAIN
from .coordinator import PolestarCoordinator, PolestarVehicleData
from .entity import OptimisticStateMixin, PolestarEntity, async_filter_supported_entities
from .utils import serialize_parking_climate_timer


@dataclass(frozen=True, kw_only=True)
class PolestarSwitchDescription(SwitchEntityDescription):
    """Switch description with on/off callables and state extractor."""

    is_on_fn: Callable[[PolestarVehicleData], bool | None]
    turn_on_fn: Callable[[PolestarCoordinator], Awaitable[Any]]
    turn_off_fn: Callable[[PolestarCoordinator], Awaitable[Any]]
    capability: str | None = None
    fetch_attr: str | None = None


SWITCHES: tuple[PolestarSwitchDescription, ...] = (
    PolestarSwitchDescription(
        key="climate",
        name="Climate",
        icon="mdi:air-conditioner",
        is_on_fn=lambda d: d.climate.is_active if d.climate else None,
        turn_on_fn=lambda c: c.async_start_climate(),
        turn_off_fn=lambda c: c.async_stop_climate(),
        capability="climate",
    ),
    PolestarSwitchDescription(
        key="precleaning",
        fetch_attr="precleaning",
        name="Pre-cleaning",
        icon="mdi:air-purifier",
        is_on_fn=lambda d: d.precleaning.is_running if d.precleaning else None,
        turn_on_fn=lambda c: c.async_start_precleaning(),
        turn_off_fn=lambda c: c.async_stop_precleaning(),
        capability="precleaning",
    ),
    PolestarSwitchDescription(
        key="charging",
        name="Override charge schedule",
        icon="mdi:ev-station",
        is_on_fn=lambda d: d.charge_override.is_overridden if d.charge_override else None,
        turn_on_fn=lambda c: c.async_start_charging(),
        turn_off_fn=lambda c: c.async_stop_charging(),
        capability="charging",
    ),
    PolestarSwitchDescription(
        key="charge_timer",
        name="Charge schedule",
        icon="mdi:clock-outline",
        entity_category=EntityCategory.CONFIG,
        is_on_fn=lambda d: d.charge_timer.timer.activated if d.charge_timer and d.charge_timer.timer else None,
        turn_on_fn=lambda c: c.async_set_charge_timer(activated=True),
        turn_off_fn=lambda c: c.async_set_charge_timer(activated=False),
        capability="charge_timer",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Polestar switches."""
    data = hass.data[DOMAIN][entry.entry_id]
    for coordinator in data["coordinators"].values():
        entities = [PolestarSwitch(coordinator, desc) for desc in SWITCHES]
        if getattr(coordinator.vehicle, "max_climate_timers", None) == 1:
            entities.extend(_climate_timer_switches(coordinator))
        async_add_entities(async_filter_supported_entities(hass, coordinator, "switch", entities))


class PolestarSwitch(OptimisticStateMixin, PolestarEntity, SwitchEntity):
    """Polestar switch entity."""

    entity_description: PolestarSwitchDescription

    def __init__(self, coordinator, description: PolestarSwitchDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self.required_fetch = description.fetch_attr
        self._attr_unique_id = f"{self._vehicle.vin}_{description.key}"

    @property
    def _schedule_paused(self) -> bool:
        return self.entity_description.key == "charge_timer" and self.coordinator.charge_schedule_paused

    @property
    def name(self) -> str:
        """The charge schedule says when an override has paused it, as the app does."""
        name = self.entity_description.name
        return f"{name} (paused)" if self._schedule_paused else name

    @property
    def suggested_object_id(self) -> str:
        """Keep "(paused)" out of the entity ID of a newly added entity."""
        return self.entity_description.name

    @property
    def extra_state_attributes(self) -> dict[str, bool] | None:
        if self.entity_description.key != "charge_timer":
            return None
        return {"paused": self._schedule_paused}

    @property
    def available(self) -> bool:
        """Return False if the car doesn't support this command."""
        cap = self.entity_description.capability
        if cap and not self.coordinator.is_command_supported(cap):
            return False
        return super().available

    @property
    def is_on(self) -> bool | None:
        if self.coordinator.data is None:
            return None
        if self._schedule_paused:
            return False
        try:
            real_value = self.entity_description.is_on_fn(self.coordinator.data)
        except (AttributeError, TypeError):
            return None
        return self._resolve_optimistic(real_value)

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._set_optimistic(True)
        try:
            await self.entity_description.turn_on_fn(self.coordinator)
        except Exception:
            self._clear_optimistic()
            raise

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._set_optimistic(False)
        try:
            await self.entity_description.turn_off_fn(self.coordinator)
        except Exception:
            self._clear_optimistic()
            raise


def _climate_timer_switches(coordinator: PolestarCoordinator) -> list[PolestarClimateTimerSwitch]:
    """The app's controls for a car with one parking climate timer."""
    return [
        PolestarClimateTimerSwitch(coordinator),
        PolestarClimateTimerRepeatSwitch(coordinator),
        *(PolestarClimateTimerDaySwitch(coordinator, day) for day in Weekday if day != Weekday.UNSPECIFIED),
    ]


class PolestarClimateTimerSwitch(PolestarEntity, SwitchEntity):
    """Turns the parking climate timer on or off."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_name = "Parking climate timer"
    _attr_icon = "mdi:car-clock"
    required_fetch = "climate_timers"

    def __init__(self, coordinator: PolestarCoordinator, key: str = "active") -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{self._vehicle.vin}_parking_climate_timer_{key}"

    @property
    def is_on(self) -> bool:
        timer = self.coordinator.climate_timer
        return timer is not None and timer.activated

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        timer = self.coordinator.climate_timer
        return {} if timer is None else serialize_parking_climate_timer(timer)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_edit_climate_timer(dt_util.now(), activated=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        if self.coordinator.climate_timer is not None:
            await self.coordinator.async_edit_climate_timer(dt_util.now(), activated=False)


class PolestarClimateTimerRepeatSwitch(PolestarClimateTimerSwitch):
    """The app's "Repeat weekly"."""

    _attr_name = "Parking climate timer repeat weekly"
    _attr_icon = "mdi:repeat"

    def __init__(self, coordinator: PolestarCoordinator) -> None:
        super().__init__(coordinator, "repeat")

    @property
    def is_on(self) -> bool:
        timer = self.coordinator.climate_timer
        return timer is not None and timer.repeat

    @property
    def extra_state_attributes(self) -> None:
        return None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_edit_climate_timer(dt_util.now(), repeat=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        if self.coordinator.climate_timer is not None:
            await self.coordinator.async_edit_climate_timer(dt_util.now(), repeat=False)


class PolestarClimateTimerDaySwitch(PolestarClimateTimerSwitch):
    """One of the app's day buttons; greyed out unless the timer repeats weekly."""

    _attr_icon = "mdi:calendar-today"

    def __init__(self, coordinator: PolestarCoordinator, day: Weekday) -> None:
        super().__init__(coordinator, day.name.lower())
        self._day = day
        self._attr_name = f"Parking climate timer {day.name.title()}"

    @property
    def available(self) -> bool:
        timer = self.coordinator.climate_timer
        return super().available and timer is not None and timer.repeat

    @property
    def is_on(self) -> bool:
        timer = self.coordinator.climate_timer
        return timer is not None and timer.repeat and self._day in timer.weekdays

    @property
    def extra_state_attributes(self) -> None:
        return None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_edit_climate_timer(dt_util.now(), day=self._day, day_selected=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_edit_climate_timer(dt_util.now(), day=self._day, day_selected=False)
