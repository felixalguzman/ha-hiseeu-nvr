"""Identity-bound camera controls and read-only diagnostics."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.button import ButtonEntity
from homeassistant.components.sensor import SensorEntity
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError

from .api import RecorderError
from .entity import Entity
from .features import ERRORS, control, detector, update_identity, verify


class Camera(Entity):
    @property
    def info(self):
        return self.coordinator.data.get("features", {}).get(self.n, {})

    @property
    def identity(self):
        return self.coordinator.data.get("identity", {}).get(self.n, {})

    @property
    def available(self):
        return super().available and self.identity.get("changed") is False

    async def execute(self, action, value):
        r = self.coordinator
        async with r.lock:
            if not self.available:
                raise HomeAssistantError("Camera or control unavailable")
            try:
                data = await r.hass.async_add_executor_job(
                    control,
                    r.client,
                    self.n,
                    r.config_entry.options["camera_identities"][str(self.n)],
                    action,
                    value,
                )
            except ERRORS:
                if action == "tracking":
                    self.info.pop("tracking", None)
                r.async_update_listeners()
                raise HomeAssistantError(
                    "Camera command not confirmed. Check the recorder."
                ) from None
            self.info.update(data)
            r.async_update_listeners()


class Tracking(Camera, SwitchEntity):
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def available(self):
        return super().available and self.is_on is not None

    @property
    def is_on(self):
        return self.info.get("tracking")

    @property
    def extra_state_attributes(self):
        return {"timeout_s": self.info.get("timeout_s")}

    async def async_turn_on(self, **kwargs):
        await self.execute("tracking", True)

    async def async_turn_off(self, **kwargs):
        await self.execute("tracking", False)


class Shield(Entity, BinarySensorEntity):
    @property
    def is_on(self):
        flag = self.coordinator.data["shield"].get("Enabled")
        return bool(flag) if flag in (0, 1) else None

    @property
    def extra_state_attributes(self):
        return {"mode": self.coordinator.data["shield"].get("Mode")}


class Changed(Entity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self):
        return self.coordinator.data["identity"].get(self.n, {}).get("changed")

    @property
    def extra_state_attributes(self):
        return {
            "previous_channel": self.coordinator.data["identity"]
            .get(self.n, {})
            .get("previous_channel")
        }


class Accept(Entity, ButtonEntity):
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def available(self):
        return (
            super().available
            and self.coordinator.data["identity"].get(self.n, {}).get("changed") is True
        )

    async def async_press(self):
        r = self.coordinator
        token = self.channel.get("_identity")
        async with r.lock:
            try:
                if not self.available:
                    raise RecorderError("No change")
                await r.hass.async_add_executor_job(verify, r.client, self.n, token)
            except ERRORS:
                raise HomeAssistantError(
                    "Camera changed or offline. Refresh first."
                ) from None
            known = {
                k: v
                for k, v in r.config_entry.options["camera_identities"].items()
                if v != token
            }
            known[str(self.n)] = token
            update_identity(r, r.data, known)
            r.cycle = 0
            r.async_update_listeners()
        await r.async_request_refresh()


class Diagnostics(Entity, SensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def info(self):
        return (
            self.coordinator.data["features"].get(self.n, {})
            if self.channel.get("online")
            else {}
        )

    @property
    def native_value(self):
        if self.coordinator.data["identity"].get(self.n, {}).get("changed"):
            return "Camera changed"
        if not self.channel.get("online"):
            return None
        return detector(
            self.info,
            str(self.n)
            in self.coordinator.config_entry.options.get("local_people", []),
        )

    @property
    def extra_state_attributes(self):
        return {
            k: self.info.get(k)
            for k in ("line", "intrusion", "image", "lamp", "alarms", "presets")
        }


class Recall(Camera, ButtonEntity):
    def __init__(self, r, n, key):
        super().__init__(r, n, "recall_" + key, "Recall preset " + key, "axis-arrow")
        self.preset = key

    @property
    def available(self):
        return super().available and self.preset in self.info.get("presets", {})

    async def async_press(self):
        await self.execute(
            "preset", (self.preset, self.info.get("presets", {}).get(self.preset))
        )


def setup_presets(r, entry, add):
    seen = set()

    @callback
    def discover():
        found = {
            (n, k) for n, f in r.data["features"].items() for k in f.get("presets", {})
        }
        if new := found - seen:
            seen.update(new)
            add([Recall(r, n, k) for n, k in sorted(new)])

    discover()
    entry.async_on_unload(r.async_add_listener(discover))
