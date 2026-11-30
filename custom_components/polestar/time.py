"""Time platform for the charge schedule and the parking climate timer departure time."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time as dt_time

from homeassistant.components.time import TimeEntity, TimeEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import PolestarCoordinator
from .entity import OptimisticStateMixin, PolestarEntity, async_filter_supported_entities


@dataclass(frozen=True, kw_only=True)
class PolestarTimeDescription(TimeEntityDescription):
    """Time description for global charge timer controls."""

    value_attr: str


TIMES: tuple[PolestarTimeDescription, ...] = (
    PolestarTimeDescription(
        key="charge_timer_start",
        name="Charge schedule start",
        icon="mdi:clock-start",
        entity_category=EntityCategory.CONFIG,
        value_attr="start",
    ),
    PolestarTimeDescription(
        key="charge_timer_stop",
        name="Charge schedule stop",
        icon="mdi:clock-end",
        entity_category=EntityCategory.CONFIG,
        value_attr="stop",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Polestar time entities."""
    data = hass.data[DOMAIN][entry.entry_id]
    entities = []
    for coordinator in data["coordinators"].values():
        for description in TIMES:
            entities.append(PolestarChargeTimerTime(coordinator, description))
        if getattr(coordinator.vehicle, "max_climate_timers", None) == 1:
            departure = [PolestarClimateTimerDeparture(coordinator)]
            entities.extend(async_filter_supported_entities(hass, coordinator, "time", departure))
    async_add_entities(entities)


class PolestarChargeTimerTime(OptimisticStateMixin, PolestarEntity, TimeEntity):
    """Time entity for charge timer start/stop configuration."""

    entity_description: PolestarTimeDescription

    def __init__(self, coordinator: PolestarCoordinator, description: PolestarTimeDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{self._vehicle.vin}_{description.key}"

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.coordinator.data is not None
            and self.coordinator.data.charge_timer is not None
            and self.coordinator.data.charge_timer.timer is not None
        )

    @property
    def native_value(self) -> dt_time | None:
        if not self.available:
            return None
        timer = self.coordinator.data.charge_timer.timer
        daily = getattr(timer, self.entity_description.value_attr)
        if daily is None:
            return None
        return self._resolve_optimistic(dt_time(hour=daily.hour, minute=daily.minute))

    async def async_set_value(self, value: dt_time) -> None:
        kwargs = {"start": value} if self.entity_description.value_attr == "start" else {"stop": value}
        self._set_optimistic(value)
        try:
            await self.coordinator.async_set_charge_timer(**kwargs)
        except Exception:
            self._clear_optimistic()
            raise


class PolestarClimateTimerDeparture(PolestarEntity, TimeEntity):
    """The departure time of a car with one parking climate timer."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_name = "Parking climate timer departure time"
    _attr_icon = "mdi:clock-outline"
    required_fetch = "climate_timers"

    def __init__(self, coordinator: PolestarCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{self._vehicle.vin}_parking_climate_timer_departure"

    @property
    def native_value(self) -> dt_time | None:
        timer = self.coordinator.climate_timer
        if timer is None:
            return None
        return dt_time(hour=timer.ready_at_hour, minute=timer.ready_at_minute)

    async def async_set_value(self, value: dt_time) -> None:
        await self.coordinator.async_edit_climate_timer(dt_util.now(), departure=value)
