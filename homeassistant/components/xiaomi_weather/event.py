"""Weather bulletin events for Xiaomi Weather."""

from typing import override

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.storage import Store

from . import alert_store
from .coordinator import XiaomiWeatherConfigEntry
from .entity import XiaomiWeatherEntity

PARALLEL_UPDATES = 0
MAX_SEEN_ALERTS = 256


async def async_setup_entry(
    hass: HomeAssistant,
    entry: XiaomiWeatherConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up weather bulletin events for a location."""
    store = alert_store(hass, entry.entry_id)
    async_add_entities(
        [XiaomiWeatherAlertEvent(entry, store, await store.async_load())]
    )


class XiaomiWeatherAlertEvent(XiaomiWeatherEntity, EventEntity):
    """Report newly observed bulletins without inferring their validity."""

    _attr_translation_key = "weather_alert"
    _attr_event_types = ["new_alert"]
    _unrecorded_attributes = frozenset({"detail", "defense"})

    def __init__(
        self,
        entry: XiaomiWeatherConfigEntry,
        store: Store[list[str]],
        seen: list[str] | None,
    ) -> None:
        """Initialize per-location bulletin history."""
        super().__init__(entry, "weather_alert")
        self._store = store
        self._seen = seen

    @override
    async def async_added_to_hass(self) -> None:
        """Use the initial report as a baseline without replaying old bulletins."""
        await super().async_added_to_hass()
        self._process_alerts(initial=True)

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Restore availability before publishing events on recovery."""
        super()._handle_coordinator_update()
        if self.coordinator.last_update_success:
            self._process_alerts()

    @callback
    def _process_alerts(self, *, initial: bool = False) -> None:
        """Remember recent IDs even when the provider temporarily drops them."""
        if (alerts := self.coordinator.data.alerts) is None:
            return

        by_id = {alert.alert_id: alert for alert in alerts if alert.alert_id}
        seen = set(self._seen or ())
        if not initial and self._seen is not None:
            for alert_id, alert in by_id.items():
                if alert_id in seen:
                    continue
                self._trigger_event(
                    "new_alert",
                    {
                        "alert_id": alert_id,
                        "location_key": alert.location_key,
                        "published_at": alert.pub_time.isoformat()
                        if alert.pub_time
                        else None,
                        "title": alert.title,
                        "type": alert.type,
                        "level": alert.level,
                        "detail": alert.detail,
                        "defense": list(alert.defense),
                    },
                )
                self.async_write_ha_state()

        # Keep all IDs in the current response, even if it exceeds the history limit.
        history = [key for key in self._seen or () if key not in by_id]
        updated = (history + list(by_id))[-max(MAX_SEEN_ALERTS, len(by_id)) :]
        if updated != self._seen:
            self._seen = updated
            self.hass.async_create_task(self._store.async_save(updated))
