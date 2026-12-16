from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)

from .entity import Entity


async def async_setup_entry(hass, entry, add):
    r = entry.runtime_data
    add(
        [
            DriveFault(r, None, "disk_fault", "HDD problem", "harddisk"),
            Health(r, None, "connected", "Recorder reachable", "server-network"),
        ]
        + [
            Health(r, n, *spec)
            for n in r.ids
            for spec in (
                ("online", "Online", "lan-connect"),
                ("healthy", "Main stream healthy", "video-check"),
            )
        ]
    )


class Health(Entity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    @property
    def available(self):
        return self.n is None or super().available

    @property
    def is_on(self):
        if self.n is None:
            return self.coordinator.last_update_success
        if self.key == "online":
            return self.channel.get("online", False)
        if not self.channel.get("online"):
            return False
        return self.result.get("healthy")


class DriveFault(Entity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self):
        codes = set(self.coordinator.data["drive_status"].values())
        if not codes or codes.intersection({1, 5, 7}):
            return True
        if codes.issubset({3, 4}):
            return False
        return None
