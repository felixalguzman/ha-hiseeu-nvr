from homeassistant.components.button import ButtonEntity

from .checks import diagnose
from .entity import Entity


async def async_setup_entry(hass, entry, add):
    r = entry.runtime_data
    add(
        [RunChecks(r, None, "run_checks", "Run diagnostics", "clipboard-pulse-outline")]
    )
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


class RunChecks(Entity, ButtonEntity):
    async def async_press(self):
        r = self.coordinator
        if r.diagnostic_task is None or r.diagnostic_task.done():
            r.diagnostic_task = r.config_entry.async_create_background_task(
                r.hass, diagnose(r), "Hiseeu diagnostics"
            )
