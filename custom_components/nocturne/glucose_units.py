"""The unit an entry shows glucose in: the setting, the unit it stands for, and who is told.

Readings are always mg/dL inside the integration; Home Assistant converts the sensors.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfBloodGlucoseConcentration
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util.unit_conversion import BloodGlucoseConcentrationConverter

from .api import NocturneApiClient
from .const import (
    CONF_APPLIED_GLUCOSE_UNIT,
    CONF_GLUCOSE_UNITS,
    DOMAIN,
    GLUCOSE_UNITS_MGDL,
    GLUCOSE_UNITS_MMOL,
    GLUCOSE_UNITS_SAME,
    NOCTURNE_UNIT_CHECK_INTERVAL_SECONDS,
)

MGDL = UnitOfBloodGlucoseConcentration.MILLIGRAMS_PER_DECILITER.value
MMOL = UnitOfBloodGlucoseConcentration.MILLIMOLE_PER_LITER.value

FIXED_UNITS = {GLUCOSE_UNITS_MGDL: MGDL, GLUCOSE_UNITS_MMOL: MMOL}

# Where the sensor component keeps the unit an integration suggested for a registered entity.
# A unit the person set on the entity is kept under SENSOR_DOMAIN instead, and wins over it.
SUGGESTED_UNIT_OPTIONS = f"{SENSOR_DOMAIN}.private"
SUGGESTED_UNIT = "suggested_unit_of_measurement"


def glucose_units_setting(options: Mapping[str, Any]) -> str:
    """Return the chosen setting. An entry from before the setting existed is mg/dL."""
    return options.get(CONF_GLUCOSE_UNITS, GLUCOSE_UNITS_MGDL)


def glucose_unit(options: Mapping[str, Any]) -> str:
    """Return the unit the entry shows glucose in.

    "Same as Nocturne" is the unit that was read when the setting was saved, never a later one.
    """
    setting = glucose_units_setting(options)
    if setting == GLUCOSE_UNITS_SAME:
        return MMOL if options.get(CONF_APPLIED_GLUCOSE_UNIT) == MMOL else MGDL
    return FIXED_UNITS.get(setting, MGDL)


def glucose_text(mgdl: float, unit: str) -> str:
    """Return a mg/dL reading as text in ``unit``, with the unit."""
    if unit == MMOL:
        return f"{BloodGlucoseConcentrationConverter.convert(float(mgdl), MGDL, MMOL):.1f} {MMOL}"
    return f"{float(mgdl):.0f} {MGDL}"


@callback
def async_apply_unit(hass: HomeAssistant, unique_id: str, unit: str) -> None:
    """Give an entity that is registered already the unit of the setting.

    Home Assistant reads the suggested unit of an entity only when it first registers it. This
    runs at every setup, so a restart between saving the setting and saving the registry heals.
    """
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(SENSOR_DOMAIN, DOMAIN, unique_id)
    if entity_id is None:
        return
    stored = registry.entities[entity_id].options.get(SUGGESTED_UNIT_OPTIONS, {})
    if stored.get(SUGGESTED_UNIT, MGDL) != unit:
        registry.async_update_entity_options(
            entity_id, SUGGESTED_UNIT_OPTIONS, {**stored, SUGGESTED_UNIT: unit}
        )


def _issue_id(entry: ConfigEntry) -> str:
    return f"nocturne_unit_differs_{entry.entry_id}"


@callback
def async_delete_unit_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Withdraw the message that Nocturne uses another unit."""
    ir.async_delete_issue(hass, DOMAIN, _issue_id(entry))


@callback
def async_watch_nocturne_unit(
    hass: HomeAssistant,
    entry: ConfigEntry,
    client: NocturneApiClient,
    display_name: Callable[[], str],
) -> None:
    """Tell the person when Nocturne uses another unit than "Same as Nocturne" was saved with.

    It only opens a repair message. The unit changes when the person saves the setting again.
    """
    if glucose_units_setting(entry.options) != GLUCOSE_UNITS_SAME:
        async_delete_unit_issue(hass, entry)
        return
    shown = glucose_unit(entry.options)

    async def _check() -> None:
        unit = await client.get_glucose_unit()
        if unit is None:
            return
        if unit == shown:
            async_delete_unit_issue(hass, entry)
            return
        ir.async_create_issue(
            hass,
            DOMAIN,
            _issue_id(entry),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="nocturne_unit_differs",
            translation_placeholders={
                "name": display_name(),
                "nocturne_unit": unit,
                "current_unit": shown,
            },
        )

    @callback
    def _start_check(_now: datetime | None = None) -> None:
        # Tied to the entry, so a slow answer cannot arrive after an unload or a reload.
        entry.async_create_background_task(hass, _check(), "nocturne glucose unit check")

    _start_check()
    entry.async_on_unload(
        async_track_time_interval(
            hass, _start_check, timedelta(seconds=NOCTURNE_UNIT_CHECK_INTERVAL_SECONDS)
        )
    )
