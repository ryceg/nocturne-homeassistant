"""The unit an entry shows glucose in: the setting, the unit it stands for, and who is told.

Readings are always mg/dL inside the integration; Home Assistant converts the sensors.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from math import isfinite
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
    CONF_KEPT_GLUCOSE_UNITS,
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


def glucose_text(mgdl: Any, unit: str) -> str | None:
    """Return a mg/dL reading as text in ``unit``, with the unit. None when it is no number."""
    try:
        mgdl = float(mgdl)
    except (TypeError, ValueError):
        return None
    if not isfinite(mgdl):
        return None
    if unit == MMOL:
        return f"{BloodGlucoseConcentrationConverter.convert(mgdl, MGDL, MMOL):.1f} {MMOL}"
    return f"{mgdl:.0f} {MGDL}"


@callback
def async_keep_setting(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Keep a copy of the setting in the entry data, and put it back when the options lost it.

    A version from before the setting replaces all options when they are saved. After a downgrade
    and an update the unit would otherwise fall back to mg/dL without the person knowing.
    """
    keys = (CONF_GLUCOSE_UNITS, CONF_APPLIED_GLUCOSE_UNIT)
    if CONF_GLUCOSE_UNITS in entry.options:
        kept = {key: entry.options[key] for key in keys if key in entry.options}
        if entry.data.get(CONF_KEPT_GLUCOSE_UNITS) != kept:
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_KEPT_GLUCOSE_UNITS: kept}
            )
    elif kept := entry.data.get(CONF_KEPT_GLUCOSE_UNITS):
        hass.config_entries.async_update_entry(entry, options={**entry.options, **kept})


@callback
def async_apply_unit(hass: HomeAssistant, entity_id: str, unit: str) -> None:
    """Give a registered entity the unit of the setting.

    Home Assistant reads the suggested unit of an entity only when it first registers it. This
    runs whenever the entity is added, so a restart between saving the setting and saving the
    registry heals, and so does an entity that comes back from the deleted ones.
    """
    registry = er.async_get(hass)
    if (entity := registry.async_get(entity_id)) is None:
        return
    stored = entity.options.get(SUGGESTED_UNIT_OPTIONS, {})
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
def async_withdraw_outdated_unit_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Withdraw the message when it no longer describes the setting, whether or not Nocturne answers."""
    issue = ir.async_get(hass).async_get_issue(DOMAIN, _issue_id(entry))
    if issue is None:
        return
    told = (issue.translation_placeholders or {}).get("current_unit")
    if glucose_units_setting(entry.options) != GLUCOSE_UNITS_SAME or told != glucose_unit(
        entry.options
    ):
        async_delete_unit_issue(hass, entry)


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
