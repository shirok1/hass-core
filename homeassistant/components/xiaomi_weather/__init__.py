"""The Xiaomi Weather integration."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .coordinator import XiaomiWeatherConfigEntry, XiaomiWeatherCoordinator

PLATFORMS = [Platform.EVENT, Platform.WEATHER]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup_entry(
    hass: HomeAssistant, entry: XiaomiWeatherConfigEntry
) -> None:
    """Fetch initial data before setting up platforms."""
    coordinator = XiaomiWeatherCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(
    hass: HomeAssistant, entry: XiaomiWeatherConfigEntry
) -> None:
    """Unload entities and their coordinator subscriptions."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)


def alert_store(hass: HomeAssistant, entry_id: str) -> Store[list[str]]:
    """Return the store for this location's recent bulletin IDs."""
    return Store(hass, 1, f"{DOMAIN}.{entry_id}.alerts")


async def async_remove_entry(
    hass: HomeAssistant, entry: XiaomiWeatherConfigEntry
) -> None:
    """Forget bulletin IDs when the location is removed."""
    await alert_store(hass, entry.entry_id).async_remove()
