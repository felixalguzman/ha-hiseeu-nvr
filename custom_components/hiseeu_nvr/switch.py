"""Per-port extended transmission controls."""

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from .api import RecorderError
from .controls import Tracking
from .entity import Entity
from .transmission import change_mode


async def async_setup_entry(hass, entry, add):
    r = entry.runtime_data
    add(
        [
            WeeklyFirmware(
                r,
                None,
                "weekly_firmware",
                "Weekly camera firmware checks",
                "calendar-sync",
            )
        ]
    )
    add(
        [
            Tracking(r, n, "tracking", "Automatic tracking", "crosshairs-gps")
            for n in r.ids
        ]
    )
    add(
        [
            Extended(r, n, "extended", "Extended transmission", "ethernet")
            for n in r.ports
            if n in r.data.get("extended", {})
        ]
    )


class Extended(Entity, SwitchEntity):
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def available(self):
        return super().available and self.is_on is not None

    @property
    def is_on(self):
        return self.coordinator.data.get("extended", {}).get(self.n)

    async def async_turn_on(self, **kwargs):
        await self._set(True)

    async def async_turn_off(self, **kwargs):
        await self._set(False)

    async def _set(self, enabled):
        r = self.coordinator
        async with r.lock:
            try:
                await r.hass.async_add_executor_job(
                    change_mode, r.client, self.n, enabled
                )
            except (RecorderError, KeyError, TypeError, AttributeError):
                r.data["extended"].pop(self.n, None)
                r.async_update_listeners()
                raise HomeAssistantError(
                    "Could not verify the port setting. Check the recorder before retrying."
                ) from None
            r.data["extended"][self.n] = enabled
            r.async_update_listeners()


class WeeklyFirmware(Entity, SwitchEntity):
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self):
        return self.coordinator.config_entry.options.get("weekly_firmware", False)

    def _set(self, enabled):
        r = self.coordinator
        r.hass.config_entries.async_update_entry(
            r.config_entry,
            options={**r.config_entry.options, "weekly_firmware": enabled},
        )
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs):
        self._set(True)

    async def async_turn_off(self, **kwargs):
        self._set(False)
