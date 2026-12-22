"""Tests for Xiaomi Weather bulletin events."""

from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from syrupy.assertion import SnapshotAssertion
from xiaomi_weather import XiaomiWeatherError, parse_weather

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers.event import async_track_state_change_event

ENTITY_ID = "event.beijing_weather_alert"


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Advance to the next scheduled weather update."""
    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_new_bulletins(
    hass: HomeAssistant,
    client: MagicMock,
    entry: MockConfigEntry,
    payload: dict[str, Any],
    freezer: FrozenDateTimeFactory,
    snapshot: SnapshotAssertion,
) -> None:
    """Skip existing bulletins and report each distinct new ID in one poll."""
    payload["alerts"] = [{"alertId": "old"}]
    client.get_weather.return_value = parse_weather(payload)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.is_state(ENTITY_ID, STATE_UNKNOWN)
    changes: list[State] = []

    @callback
    def capture(event: Event[EventStateChangedData]) -> None:
        state = event.data["new_state"]
        assert state is not None
        changes.append(state)

    unsubscribe = async_track_state_change_event(hass, ENTITY_ID, capture)
    payload["alerts"] = [
        {"alertId": "old", "detail": "Revised"},
        {"title": "No identifier"},
        {"alertId": "fog"},
        {"alertId": "fog"},
        {
            "alertId": "wind",
            "locationKey": "weathercn:101010100",
            "pubTime": "2026-12-17T16:00:00+08:00",
            "type": "大风",
            "level": "蓝色",
            "title": "大风蓝色预警",
            "detail": "预计未来24小时内有大风。",
            "defense": [{"defenseText": "注意防风。"}],
        },
    ]
    client.get_weather.return_value = parse_weather(payload)
    await _poll(hass, freezer)
    payload["alerts"].reverse()
    client.get_weather.return_value = parse_weather(payload)
    await _poll(hass, freezer)
    unsubscribe()
    assert [state.attributes["alert_id"] for state in changes] == ["fog", "wind"]
    assert changes[0].state != changes[1].state
    assert [dict(state.attributes) for state in changes] == snapshot
    assert client.get_weather.await_count == 3


async def test_recovery(
    hass: HomeAssistant,
    client: MagicMock,
    entry: MockConfigEntry,
    payload: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    """Wait for a valid baseline and retain it across failures and missing data."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client.get_weather.return_value = parse_weather(
        {**payload, "alerts": [{"alertId": "old"}]}
    )
    await _poll(hass, freezer)
    assert hass.states.is_state(ENTITY_ID, STATE_UNKNOWN)
    client.get_weather.return_value = parse_weather(payload)
    await _poll(hass, freezer)
    client.get_weather.side_effect = XiaomiWeatherError
    await _poll(hass, freezer)
    assert hass.states.is_state(ENTITY_ID, STATE_UNAVAILABLE)
    client.get_weather.side_effect = None
    payload["alerts"] = [{"alertId": "new"}, {"alertId": "old"}]
    client.get_weather.return_value = parse_weather(payload)
    await _poll(hass, freezer)
    state = hass.states.get(ENTITY_ID)
    assert state is not None
    assert state.attributes["alert_id"] == "new"


async def test_history_on_reload(
    hass: HomeAssistant,
    client: MagicMock,
    entry: MockConfigEntry,
    payload: dict[str, Any],
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    """Remember IDs absent on reload and forget them on removal."""
    payload["alerts"] = []
    client.get_weather.return_value = parse_weather(payload)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    alerts = [{"alertId": "rain"}]
    client.get_weather.return_value = parse_weather({**payload, "alerts": alerts})
    await _poll(hass, freezer)
    first = hass.states.get(ENTITY_ID)
    assert first is not None
    assert first.attributes["alert_id"] == "rain"
    client.get_weather.return_value = parse_weather(payload)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    client.get_weather.return_value = parse_weather({**payload, "alerts": alerts})
    await _poll(hass, freezer)
    assert hass.states.is_state(ENTITY_ID, first.state)
    store_key = f"xiaomi_weather.{entry.entry_id}.alerts"
    assert store_key in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    assert store_key not in hass_storage
