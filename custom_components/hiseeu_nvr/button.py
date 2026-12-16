from homeassistant.components.button import ButtonEntity

from .entity import Entity


async def async_setup_entry(hass, entry, add):
    r = entry.runtime_data
    add(
        [
            TestStream(r, n, "probe", "Test main stream", "play-circle-outline")
            for n in r.ids
        ]
    )


class TestStream(Entity, ButtonEntity):
    @property
    def available(self):
        return super().available and self.channel.get("online", False)

    async def async_press(self):
        await self.coordinator.test(self.n)
