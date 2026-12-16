from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import DOMAIN


class Entity(CoordinatorEntity):
    _attr_has_entity_name = True

    def __init__(self, recorder, n, key, label, icon):
        super().__init__(recorder)
        self.n = n
        self.key = key
        self._attr_name = label
        self._attr_icon = "mdi:" + icon
        info = recorder.info
        uid = info["uid"]
        ident = uid if n is None else f"{uid}_{n}"
        self._attr_unique_id = f"{ident}_{key}"
        if n is None:
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, uid)},
                name="Hiseeu NVR",
                manufacturer="Hiseeu",
                model=info["model"],
                sw_version=info["firmware"],
            )
        else:
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, ident)},
                via_device=(DOMAIN, uid),
                name=f"Hiseeu channel {n}",
                manufacturer="Hiseeu",
                model=self.channel.get("model"),
                sw_version=self.coordinator.data["firmware"].get(n),
            )

    @property
    def channel(self):
        return self.coordinator.data["channels"].get(self.n, {})

    @property
    def result(self):
        return self.coordinator.results.get(self.n, {})
