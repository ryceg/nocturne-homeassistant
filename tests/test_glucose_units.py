"""The glucose unit setting: who gets which unit, and that nothing changes it unasked."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import (
    SOURCE_USER,
    ConfigEntry,
    ConfigEntryDisabler,
    ConfigEntryState,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from nocturne_py import ApiException, ApsSnapshot
from pytest_homeassistant_custom_component.common import (
    async_capture_events,
    async_fire_time_changed,
)
from urllib3.exceptions import MaxRetryError

from custom_components.nocturne.api import NocturneApiClient
from custom_components.nocturne.const import (
    CONF_APPLIED_GLUCOSE_UNIT,
    CONF_GLUCOSE_UNITS,
    CONF_INSTANCE_URL,
    CONF_NOTIFY_SERVICES,
    DOMAIN,
    EVENT_NOCTURNE_ALERT,
    GLUCOSE_UNITS_MGDL,
    GLUCOSE_UNITS_MMOL,
    GLUCOSE_UNITS_SAME,
    NOCTURNE_UNIT_CHECK_INTERVAL_SECONDS,
)
from custom_components.nocturne.glucose_units import MGDL, MMOL, glucose_text
from tests import fixtures

from .conftest import INSTANCE_URL, make_api_client, make_entry, set_up
from .test_config_flow import NEW_TOKEN
from .test_strings import STRINGS

STORED = Path(__file__).parent / "stored_by_previous_version.json"
GLUCOSE = "sensor.nocturne_current_glucose"
PREDICTED = "sensor.nocturne_predicted_bg"
READ_UNIT = "custom_components.nocturne.config_flow.NocturneApiClient.get_glucose_unit"
WARNING = "Check your automations first. A limit such as 70 means something else in mmol/L."

SAME_MGDL = {CONF_GLUCOSE_UNITS: GLUCOSE_UNITS_SAME, CONF_APPLIED_GLUCOSE_UNIT: MGDL}
SAME_MMOL = {CONF_GLUCOSE_UNITS: GLUCOSE_UNITS_SAME, CONF_APPLIED_GLUCOSE_UNIT: MMOL}
FIXED_MGDL = {CONF_GLUCOSE_UNITS: GLUCOSE_UNITS_MGDL}
FIXED_MMOL = {CONF_GLUCOSE_UNITS: GLUCOSE_UNITS_MMOL}


def shown(hass: HomeAssistant, entity_id: str = GLUCOSE) -> tuple[float, str]:
    state = hass.states.get(entity_id)
    return round(float(state.state), 1), state.attributes["unit_of_measurement"]


def registered(hass: HomeAssistant, entity_id: str = GLUCOSE) -> er.RegistryEntry:
    return er.async_get(hass).async_get(entity_id)


def unit_issues(hass: HomeAssistant) -> list[ir.IssueEntry]:
    return [issue for issue in ir.async_get(hass).issues.values() if issue.domain == DOMAIN]


async def settle(hass: HomeAssistant) -> None:
    await hass.async_block_till_done(wait_background_tasks=True)


async def alert_message(hass: HomeAssistant, stubs, url: str = INSTANCE_URL, **overrides) -> str:
    events = async_capture_events(hass, EVENT_NOCTURNE_ALERT)
    await stubs.signalr[url].callbacks["on_alert_dispatch"](fixtures.alert_dispatch(**overrides))
    await hass.async_block_till_done()
    return events[0].data["message"]


async def save_options(
    hass: HomeAssistant, entry: ConfigEntry, setting: str, read: str | None = None, **other
) -> dict:
    """Submit the first form of the options."""
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    with patch(READ_UNIT, return_value=read):
        result = await hass.config_entries.options.async_configure(
            flow["flow_id"], {CONF_GLUCOSE_UNITS: setting, **other}
        )
        await settle(hass)
    return result


async def confirm(hass: HomeAssistant, result: dict) -> dict:
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    await settle(hass)
    return result


@pytest.fixture
async def updated(reauth_hass, stubs, hass_storage):
    """Load what the version before the setting stored, with the version that has it."""

    async def load(change=None) -> ConfigEntry:
        stored = json.loads(STORED.read_text(encoding="utf-8"))
        if change is not None:
            change(stored["core.entity_registry"]["data"]["entities"])
        hass_storage.update(stored)
        registry = er.async_get(reauth_hass)
        # The store of the test harness does not migrate what another version stored.
        registry._store = er.EntityRegistryStore(
            reauth_hass, er.STORAGE_VERSION_MAJOR, er.STORAGE_KEY,
            minor_version=er.STORAGE_VERSION_MINOR,
        )
        await registry.async_load()
        await reauth_hass.config_entries.async_initialize()
        client = make_api_client()
        client.get_glucose_unit.return_value = MMOL
        client.get_latest_aps_snapshot.return_value = ApsSnapshot(eventual_bg=99)
        stubs.clients[INSTANCE_URL] = client
        (entry,) = reauth_hass.config_entries.async_entries(DOMAIN)
        assert entry.options == {}
        assert registered(reauth_hass).config_entry_id == entry.entry_id
        assert await reauth_hass.config_entries.async_setup(entry.entry_id)
        await settle(reauth_hass)
        return entry

    return load


class TestAnUpdate:
    async def test_the_unit_stays_mgdl_everywhere(self, reauth_hass, stubs, updated):
        stored = json.loads(STORED.read_text(encoding="utf-8"))
        before = {
            entity["entity_id"]: entity["options"]
            for entity in stored["core.entity_registry"]["data"]["entities"]
        }

        entry = await updated()

        assert shown(reauth_hass) == (120.0, MGDL)
        assert shown(reauth_hass, PREDICTED) == (99.0, MGDL)
        for entity_id in (GLUCOSE, PREDICTED):
            assert registered(reauth_hass, entity_id).unit_of_measurement == MGDL
            assert registered(reauth_hass, entity_id).options == before[entity_id]
        assert await alert_message(reauth_hass, stubs) == "Urgent Low: Glucose is 55 mg/dL"
        assert entry.options == {}
        assert unit_issues(reauth_hass) == []

    async def test_the_unit_stays_after_reloads_and_after_the_unit_system_changes(
        self, reauth_hass, updated
    ):
        entry = await updated()
        for units in ("us_customary", "metric"):
            await reauth_hass.config.async_update(unit_system=units)
            assert await reauth_hass.config_entries.async_reload(entry.entry_id)
            await settle(reauth_hass)
            assert shown(reauth_hass) == (120.0, MGDL)

    async def test_an_entity_set_to_mmol_by_hand_stays_mmol(self, reauth_hass, stubs, updated):
        def by_hand(entities):
            entities[0]["options"]["sensor"]["unit_of_measurement"] = MMOL
            entities[0]["unit_of_measurement"] = MMOL

        await updated(by_hand)

        assert shown(reauth_hass) == (6.7, MMOL)
        assert shown(reauth_hass, PREDICTED) == (99.0, MGDL)
        assert await alert_message(reauth_hass, stubs) == "Urgent Low: Glucose is 55 mg/dL"

    async def test_the_options_show_mgdl_and_saving_them_untouched_changes_no_unit(
        self, reauth_hass, stubs, updated
    ):
        reauth_hass.services.async_register("notify", "phone", AsyncMock())
        entry = await updated()
        flow = await reauth_hass.config_entries.options.async_init(entry.entry_id)
        assert flow["data_schema"]({})[CONF_GLUCOSE_UNITS] == GLUCOSE_UNITS_MGDL

        result = await reauth_hass.config_entries.options.async_configure(
            flow["flow_id"], {CONF_NOTIFY_SERVICES: ["phone"]}
        )
        await settle(reauth_hass)

        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert shown(reauth_hass) == (120.0, MGDL)

    async def test_a_reauthentication_leaves_the_setting_absent(self, reauth_hass, updated):
        entry = await updated()
        reauth_hass.config_entries.async_update_entry(
            entry, data={**entry.data, "token": {**entry.data["token"], "access_token": "new"}}
        )
        assert await reauth_hass.config_entries.async_reload(entry.entry_id)
        await settle(reauth_hass)

        assert entry.options == {}
        assert shown(reauth_hass) == (120.0, MGDL)

    async def test_the_person_can_change_it_after_the_warning(self, reauth_hass, stubs, updated):
        entry = await updated()

        result = await save_options(reauth_hass, entry, GLUCOSE_UNITS_MMOL)
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "confirm_unit"
        assert result["description_placeholders"] == {"current_unit": MGDL, "new_unit": MMOL}
        assert shown(reauth_hass) == (120.0, MGDL)
        assert entry.options == {}

        await confirm(reauth_hass, result)
        for entity_id, value in ((GLUCOSE, 6.7), (PREDICTED, 5.5)):
            assert shown(reauth_hass, entity_id) == (value, MMOL)
            assert registered(reauth_hass, entity_id).unit_of_measurement == MMOL
            assert (
                registered(reauth_hass, entity_id).options["sensor"]["suggested_display_precision"]
                == 1
            )
        assert await alert_message(reauth_hass, stubs) == "Urgent Low: Glucose is 3.1 mmol/L"

        result = await save_options(reauth_hass, entry, GLUCOSE_UNITS_MGDL)
        assert result["step_id"] == "confirm_unit"
        await confirm(reauth_hass, result)
        assert shown(reauth_hass) == (120.0, MGDL)
        assert (
            registered(reauth_hass).options["sensor"]["suggested_display_precision"] == 0
        )


async def finish_setup(
    hass, hass_client_no_auth, aioclient_mock, user_input: dict, read: str | None
) -> dict:
    aioclient_mock.get(
        f"{INSTANCE_URL}/.well-known/openid-configuration",
        json={
            "authorization_endpoint": f"{INSTANCE_URL}/oauth/authorize",
            "token_endpoint": f"{INSTANCE_URL}/oauth/token",
            "registration_endpoint": f"{INSTANCE_URL}/oauth/register",
        },
    )
    aioclient_mock.post(f"{INSTANCE_URL}/oauth/register", json={"client_id": "client"})
    aioclient_mock.post(f"{INSTANCE_URL}/oauth/token", json=NEW_TOKEN)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    connect = "custom_components.nocturne.config_flow.NocturneApiClient.validate_connection"
    with patch(connect, return_value=False):
        failed = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_INSTANCE_URL: INSTANCE_URL, **user_input}
        )
    assert failed["errors"] == {"base": "cannot_connect"}
    kept = failed["data_schema"]({CONF_INSTANCE_URL: INSTANCE_URL})
    assert kept[CONF_GLUCOSE_UNITS] == user_input.get(CONF_GLUCOSE_UNITS, GLUCOSE_UNITS_SAME)
    with patch(connect, return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], kept)
    state = result["url"].split("state=")[1].split("&")[0]
    client = await hass_client_no_auth()
    assert (await client.get(f"/auth/external/callback?code=c&state={state}")).status == 200
    with patch(READ_UNIT, return_value=read):
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
        await settle(hass)
    return result


class TestANewEntry:
    @pytest.mark.parametrize(
        ("user_input", "read", "options", "expected"),
        [
            ({}, MMOL, SAME_MMOL, (6.7, MMOL)),
            ({}, MGDL, SAME_MGDL, (120.0, MGDL)),
            (FIXED_MGDL, MMOL, FIXED_MGDL, (120.0, MGDL)),
            (FIXED_MMOL, MGDL, FIXED_MMOL, (6.7, MMOL)),
        ],
    )
    async def test_each_choice(
        self, reauth_hass, stubs, hass_client_no_auth, aioclient_mock,
        user_input, read, options, expected,
    ):
        result = await finish_setup(
            reauth_hass, hass_client_no_auth, aioclient_mock, user_input, read
        )

        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["result"].options == options
        assert shown(reauth_hass) == expected
        assert registered(reauth_hass).unit_of_measurement == expected[1]

    async def test_an_unreadable_unit_is_said_and_starts_in_mgdl(
        self, reauth_hass, stubs, hass_client_no_auth, aioclient_mock
    ):
        result = await finish_setup(reauth_hass, hass_client_no_auth, aioclient_mock, {}, None)
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "unit_not_read"
        assert result["description_placeholders"] == {"unit": MGDL}

        result = await reauth_hass.config_entries.flow.async_configure(result["flow_id"], {})
        await settle(reauth_hass)
        assert result["result"].options == SAME_MGDL
        assert shown(reauth_hass) == (120.0, MGDL)

    async def test_removing_and_adding_an_entry_again_starts_from_the_new_setting(
        self, reauth_hass, stubs
    ):
        first = make_entry(expires_in=3600, options=SAME_MMOL)
        await set_up(reauth_hass, first)
        assert shown(reauth_hass) == (6.7, MMOL)
        await reauth_hass.config_entries.async_remove(first.entry_id)
        await settle(reauth_hass)

        second = make_entry(expires_in=3600, options=FIXED_MGDL)
        second.add_to_hass(reauth_hass)
        assert await reauth_hass.config_entries.async_setup(second.entry_id)
        await settle(reauth_hass)
        assert shown(reauth_hass) == (120.0, MGDL)


class TestOptions:
    async def test_same_as_nocturne_with_the_same_unit_needs_no_warning(self, reauth_hass, stubs):
        entry = make_entry(expires_in=3600)
        await set_up(reauth_hass, entry)

        result = await save_options(reauth_hass, entry, GLUCOSE_UNITS_SAME, read=MGDL)

        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert entry.options[CONF_APPLIED_GLUCOSE_UNIT] == MGDL
        assert shown(reauth_hass) == (120.0, MGDL)

    async def test_same_as_nocturne_with_another_unit_warns_first(self, reauth_hass, stubs):
        entry = make_entry(expires_in=3600)
        await set_up(reauth_hass, entry)

        result = await save_options(reauth_hass, entry, GLUCOSE_UNITS_SAME, read=MMOL)
        assert result["step_id"] == "confirm_unit"
        assert shown(reauth_hass) == (120.0, MGDL)

        await confirm(reauth_hass, result)
        assert shown(reauth_hass) == (6.7, MMOL)

    @pytest.mark.parametrize(
        ("options", "expected"), [(FIXED_MMOL, (6.7, MMOL)), ({}, (120.0, MGDL))]
    )
    async def test_an_unreadable_unit_leaves_the_unit_as_it_is(
        self, reauth_hass, stubs, options, expected
    ):
        entry = make_entry(expires_in=3600, options=options)
        await set_up(reauth_hass, entry)

        result = await save_options(reauth_hass, entry, GLUCOSE_UNITS_SAME, read=None)
        assert result["step_id"] == "unit_not_read"
        assert result["description_placeholders"] == {"unit": expected[1]}
        await confirm(reauth_hass, result)

        assert entry.options[CONF_GLUCOSE_UNITS] == GLUCOSE_UNITS_SAME
        assert shown(reauth_hass) == expected

        result = await save_options(reauth_hass, entry, GLUCOSE_UNITS_SAME, read=None)
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert shown(reauth_hass) == expected

    @pytest.mark.parametrize("by_hand", [MGDL, MMOL])
    async def test_a_unit_set_on_an_entity_wins_over_every_change(
        self, reauth_hass, stubs, by_hand
    ):
        entry = make_entry(expires_in=3600)
        await set_up(reauth_hass, entry)
        er.async_get(reauth_hass).async_update_entity_options(
            GLUCOSE, "sensor", {"unit_of_measurement": by_hand}
        )

        for setting in (GLUCOSE_UNITS_MMOL, GLUCOSE_UNITS_MGDL):
            await confirm(reauth_hass, await save_options(reauth_hass, entry, setting))
            assert shown(reauth_hass)[1] == by_hand
            assert registered(reauth_hass).options["sensor"]["unit_of_measurement"] == by_hand

    async def test_two_entries_keep_their_own_units(self, reauth_hass, stubs):
        first_url, second_url = "https://first.example.com", "https://second.example.com"
        first = make_entry(first_url, "first", expires_in=3600)
        second = make_entry(second_url, "second", expires_in=3600, options=FIXED_MMOL)
        await set_up(reauth_hass, first, second)

        def units() -> dict[str, str]:
            return {
                e.config_entry_id: reauth_hass.states.get(e.entity_id).attributes[
                    "unit_of_measurement"
                ]
                for e in er.async_get(reauth_hass).entities.values()
                if e.unique_id.endswith("current_glucose")
            }

        assert units() == {first.entry_id: MGDL, second.entry_id: MMOL}
        assert "55 mg/dL" in await alert_message(reauth_hass, stubs, first_url)
        assert "3.1 mmol/L" in await alert_message(reauth_hass, stubs, second_url)

        await confirm(reauth_hass, await save_options(reauth_hass, second, GLUCOSE_UNITS_MGDL))
        await confirm(reauth_hass, await save_options(reauth_hass, first, GLUCOSE_UNITS_MMOL))
        assert units() == {first.entry_id: MMOL, second.entry_id: MGDL}


class TestARestartInTheMiddleOfTheChange:
    @pytest.mark.parametrize(
        ("options", "registry_unit", "expected"),
        [(FIXED_MMOL, None, (6.7, MMOL)), ({}, MMOL, (120.0, MGDL)), (FIXED_MGDL, MMOL, (120.0, MGDL))],
        ids=["only the setting was saved", "only the registry, old entry", "only the registry"],
    )
    async def test_the_sensors_follow_the_saved_setting(
        self, reauth_hass, stubs, options, registry_unit, expected
    ):
        entry = make_entry(expires_in=3600, options=options)
        entry.add_to_hass(reauth_hass)
        registry = er.async_get(reauth_hass)
        entity = registry.async_get_or_create(
            "sensor", DOMAIN, f"{entry.entry_id}_current_glucose",
            suggested_object_id="nocturne_current_glucose", config_entry=entry,
            unit_of_measurement=registry_unit or MGDL,
        )
        if registry_unit is not None:
            registry.async_update_entity_options(
                entity.entity_id, "sensor.private", {"suggested_unit_of_measurement": registry_unit}
            )
        states = async_capture_events(reauth_hass, "state_changed")

        assert await reauth_hass.config_entries.async_setup(entry.entry_id)
        await settle(reauth_hass)

        assert shown(reauth_hass) == expected
        assert {
            e.data["new_state"].attributes["unit_of_measurement"]
            for e in states
            if e.data["entity_id"] == GLUCOSE
        } == {expected[1]}


class TestNocturneChangesItsUnitLater:
    @pytest.fixture
    async def entry(self, reauth_hass, stubs) -> ConfigEntry:
        entry = make_entry(expires_in=3600, options=SAME_MGDL)
        await set_up(reauth_hass, entry)
        await settle(reauth_hass)
        assert unit_issues(reauth_hass) == []
        return entry

    async def later(self, hass, stubs, unit: str | None) -> None:
        stubs.clients[INSTANCE_URL].get_glucose_unit.return_value = unit
        async_fire_time_changed(
            hass,
            dt_util.utcnow() + timedelta(seconds=NOCTURNE_UNIT_CHECK_INTERVAL_SECONDS + 1),
        )
        await settle(hass)

    async def test_the_person_is_told_and_nothing_changes_until_they_save(
        self, reauth_hass, stubs, entry
    ):
        await self.later(reauth_hass, stubs, MMOL)

        (issue,) = unit_issues(reauth_hass)
        assert issue.translation_key == "nocturne_unit_differs"
        assert issue.translation_placeholders == {
            "name": "nocturne.example.com", "nocturne_unit": MMOL, "current_unit": MGDL,
        }
        assert shown(reauth_hass) == (120.0, MGDL)
        assert await reauth_hass.config_entries.async_reload(entry.entry_id)
        await settle(reauth_hass)
        assert shown(reauth_hass) == (120.0, MGDL)
        assert len(unit_issues(reauth_hass)) == 1

        result = await save_options(reauth_hass, entry, GLUCOSE_UNITS_SAME, read=MMOL)
        await confirm(reauth_hass, result)
        assert shown(reauth_hass) == (6.7, MMOL)
        assert unit_issues(reauth_hass) == []

    async def test_a_failed_read_neither_tells_nor_changes(self, reauth_hass, stubs, entry):
        await self.later(reauth_hass, stubs, None)
        assert unit_issues(reauth_hass) == []
        assert shown(reauth_hass) == (120.0, MGDL)

    async def test_choosing_the_unit_closes_the_message(self, reauth_hass, stubs, entry):
        await self.later(reauth_hass, stubs, MMOL)
        result = await save_options(reauth_hass, entry, GLUCOSE_UNITS_MGDL)
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await settle(reauth_hass)
        assert unit_issues(reauth_hass) == []

    async def test_the_message_closes_when_the_units_agree_again(self, reauth_hass, stubs, entry):
        await self.later(reauth_hass, stubs, MMOL)
        stubs.clients[INSTANCE_URL].get_glucose_unit.return_value = MGDL
        assert await reauth_hass.config_entries.async_reload(entry.entry_id)
        await settle(reauth_hass)
        assert unit_issues(reauth_hass) == []

    async def test_removing_the_entry_closes_the_message(self, reauth_hass, stubs, entry):
        await self.later(reauth_hass, stubs, MMOL)
        await reauth_hass.config_entries.async_remove(entry.entry_id)
        await settle(reauth_hass)
        assert unit_issues(reauth_hass) == []


class TestWhatAReviewFound:
    """One test for each fault that a review of the setting found."""

    @pytest.mark.parametrize(
        ("options", "setting", "expected"),
        [(FIXED_MMOL, GLUCOSE_UNITS_MGDL, (120.0, MGDL)), ({}, GLUCOSE_UNITS_MMOL, (6.7, MMOL))],
    )
    async def test_a_deleted_entity_comes_back_in_the_new_unit(
        self, reauth_hass, stubs, options, setting, expected
    ):
        entry = make_entry(expires_in=3600, options=options)
        await set_up(reauth_hass, entry)
        er.async_get(reauth_hass).async_remove(GLUCOSE)
        await settle(reauth_hass)
        states = async_capture_events(reauth_hass, "state_changed")

        await confirm(reauth_hass, await save_options(reauth_hass, entry, setting))
        assert shown(reauth_hass) == expected
        assert {
            e.data["new_state"].attributes["unit_of_measurement"]
            for e in states
            if e.data["entity_id"] == GLUCOSE and e.data["new_state"]
        } == {expected[1]}
        assert registered(reauth_hass).unit_of_measurement == expected[1]
        assert await reauth_hass.config_entries.async_reload(entry.entry_id)
        await settle(reauth_hass)
        assert shown(reauth_hass) == expected

    @pytest.mark.parametrize("options", [FIXED_MMOL, SAME_MMOL])
    async def test_a_downgrade_that_drops_the_setting_does_not_change_the_unit(
        self, reauth_hass, stubs, options
    ):
        entry = make_entry(expires_in=3600, options=options)
        await set_up(reauth_hass, entry)
        # What the options of the version before the setting store.
        reauth_hass.config_entries.async_update_entry(entry, options={CONF_NOTIFY_SERVICES: []})

        assert await reauth_hass.config_entries.async_reload(entry.entry_id)
        await settle(reauth_hass)

        assert shown(reauth_hass) == (6.7, MMOL)
        assert entry.options == {CONF_NOTIFY_SERVICES: [], **options}

    @pytest.fixture
    async def told(self, reauth_hass, stubs) -> ConfigEntry:
        """An entry whose person was told that Nocturne uses mmol/L."""
        entry = make_entry(expires_in=3600, options=SAME_MGDL)
        client = make_api_client()
        client.get_glucose_unit.return_value = MMOL
        stubs.clients[INSTANCE_URL] = client
        await set_up(reauth_hass, entry)
        await settle(reauth_hass)
        assert len(unit_issues(reauth_hass)) == 1
        return entry

    async def test_the_message_closes_after_the_change_without_an_answer(
        self, reauth_hass, stubs, told
    ):
        stubs.clients[INSTANCE_URL].get_glucose_unit.return_value = None
        result = await save_options(reauth_hass, told, GLUCOSE_UNITS_SAME, read=MMOL)
        await confirm(reauth_hass, result)
        assert unit_issues(reauth_hass) == []

    async def test_the_message_closes_while_the_server_is_down(self, reauth_hass, stubs, told):
        stubs.clients[INSTANCE_URL].get_latest_glucose.side_effect = OSError
        await save_options(reauth_hass, told, GLUCOSE_UNITS_MGDL)
        assert told.state is ConfigEntryState.SETUP_RETRY
        assert unit_issues(reauth_hass) == []

    async def test_the_message_closes_when_the_entry_is_disabled(self, reauth_hass, told):
        await reauth_hass.config_entries.async_set_disabled_by(
            told.entry_id, ConfigEntryDisabler.USER
        )
        await settle(reauth_hass)
        assert unit_issues(reauth_hass) == []

    async def test_a_change_while_the_not_read_form_is_open_is_confirmed(self, reauth_hass, stubs):
        entry = make_entry(expires_in=3600)
        await set_up(reauth_hass, entry)
        waiting = await save_options(reauth_hass, entry, GLUCOSE_UNITS_SAME, read=None)
        await confirm(reauth_hass, await save_options(reauth_hass, entry, GLUCOSE_UNITS_MMOL))

        result = await confirm(reauth_hass, waiting)
        assert result["step_id"] == "confirm_unit"
        assert shown(reauth_hass) == (6.7, MMOL)

    async def test_an_alert_with_an_unusable_reading_is_still_sent(self, reauth_hass, stubs):
        await set_up(reauth_hass, make_entry(expires_in=3600))
        assert await alert_message(reauth_hass, stubs, glucoseValue="high") == "Urgent Low"

    async def test_an_empty_answer_is_an_unread_unit(self):
        with patch("custom_components.nocturne.api.StatusApi") as api:
            api.return_value.status_get_status.return_value = None
            assert await NocturneApiClient(INSTANCE_URL).get_glucose_unit() is None


class TestReadingTheUnit:
    @pytest.mark.parametrize(
        ("settings", "unit"),
        [
            ({"units": "mmol"}, MMOL),
            ({"units": "mmol/L"}, MMOL),
            ({"units": "mg/dl"}, MGDL),
            ({"units": "stones"}, None),
            ({"units": 5}, None),
            ({}, None),
            (None, None),
        ],
    )
    async def test_the_spellings_of_nocturne(self, settings, unit):
        with patch("custom_components.nocturne.api.StatusApi") as api:
            api.return_value.status_get_status.return_value.settings = settings
            assert await NocturneApiClient(INSTANCE_URL).get_glucose_unit() == unit

    async def test_it_asks_for_no_token(self):
        provider = AsyncMock()
        with patch("custom_components.nocturne.api.StatusApi") as api:
            api.return_value.status_get_status.return_value.settings = {"units": "mmol"}
            await NocturneApiClient(INSTANCE_URL, token_provider=provider).get_glucose_unit()
        provider.assert_not_awaited()

    @pytest.mark.parametrize(
        "error",
        [ApiException(status=500), MaxRetryError(None, "/"), OSError(), TimeoutError(), ValueError(), LookupError()],
    )
    async def test_a_failed_read_is_none(self, error):
        with patch("custom_components.nocturne.api.StatusApi") as api:
            api.return_value.status_get_status.side_effect = error
            assert await NocturneApiClient(INSTANCE_URL).get_glucose_unit() is None


@pytest.mark.parametrize(
    ("mgdl", "unit", "text"),
    [
        (55, MGDL, "55 mg/dL"),
        (69.7, MGDL, "70 mg/dL"),
        (55, MMOL, "3.1 mmol/L"),
        (180, MMOL, "10.0 mmol/L"),
        (0, MMOL, "0.0 mmol/L"),
        ("55", MMOL, "3.1 mmol/L"),
        ("high", MGDL, None),
        (float("nan"), MGDL, None),
        (None, MGDL, None),
    ],
)
def test_rounding_of_the_alert_text(mgdl, unit, text):
    assert glucose_text(mgdl, unit) == text


class TestLogGlucose:
    @pytest.fixture(params=[{}, FIXED_MGDL, FIXED_MMOL, SAME_MMOL])
    async def client(self, request, reauth_hass, stubs):
        await set_up(reauth_hass, make_entry(expires_in=3600, options=request.param))
        return stubs.clients[INSTANCE_URL]

    async def log(self, hass, **data) -> None:
        await hass.services.async_call(DOMAIN, "log_glucose", data, blocking=True)

    @pytest.mark.parametrize(
        ("data", "mgdl"),
        [
            ({"value": 110}, 110),
            ({"value": 20}, 20),
            ({"value": 600, "unit": MGDL}, 600),
            ({"value": 5.5, "unit": MMOL}, 99.1),
            ({"value": 1.1, "unit": MMOL}, 19.8),
            ({"value": 33.3, "unit": MMOL}, 600),
        ],
    )
    async def test_the_value_is_in_its_own_unit_whatever_the_setting(
        self, reauth_hass, client, data, mgdl
    ):
        await self.log(reauth_hass, **data)
        assert client.create_glucose.await_args.kwargs["mgdl"] == mgdl

    @pytest.mark.parametrize(
        ("data", "low", "high"),
        [
            ({"value": 5.5}, "20", "600"),
            ({"value": 5.5, "unit": MGDL}, "20", "600"),
            ({"value": 601}, "20", "600"),
            ({"value": 110, "unit": MMOL}, "1.1", "33.3"),
            ({"value": 1, "unit": MMOL}, "1.1", "33.3"),
            ({"value": float("nan")}, "20", "600"),
        ],
    )
    async def test_a_value_outside_the_limits_of_its_unit_is_refused(
        self, reauth_hass, client, data, low, high
    ):
        with pytest.raises(ServiceValidationError) as err:
            await self.log(reauth_hass, **data)

        assert err.value.translation_key == "glucose_out_of_range"
        assert err.value.translation_placeholders == {
            "value": f"{data['value']:g}", "unit": data.get("unit", MGDL), "low": low, "high": high,
        }
        client.create_glucose.assert_not_awaited()
        client.create_meter_glucose.assert_not_awaited()


def test_the_words_of_the_setting():
    for flow, step in (("config", "user"), ("options", "init")):
        assert STRINGS[flow]["step"][step]["data"][CONF_GLUCOSE_UNITS] == "Glucose units"
        assert WARNING in STRINGS[flow]["step"][step]["data_description"][CONF_GLUCOSE_UNITS]
    assert STRINGS["options"]["step"]["confirm_unit"]["description"].startswith(WARNING)
    assert STRINGS["selector"]["glucose_units"]["options"] == {
        GLUCOSE_UNITS_SAME: "Same as Nocturne",
        GLUCOSE_UNITS_MGDL: "mg/dL",
        GLUCOSE_UNITS_MMOL: "mmol/L",
    }


async def test_an_entry_loads_while_the_unit_cannot_be_read(reauth_hass, stubs):
    client = make_api_client()
    client.get_glucose_unit.return_value = None
    stubs.clients[INSTANCE_URL] = client
    entry = make_entry(expires_in=3600, options=SAME_MMOL)
    await set_up(reauth_hass, entry)
    await settle(reauth_hass)

    assert entry.state is ConfigEntryState.LOADED
    assert shown(reauth_hass) == (6.7, MMOL)
    assert unit_issues(reauth_hass) == []
