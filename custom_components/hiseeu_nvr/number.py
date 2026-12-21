"""Image controls bound to the accepted camera."""

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from .camera_health import SLIDERS, set_image
from .controls import Camera
from .features import ERRORS


async def async_setup_entry(hass, entry, add):
    r = entry.runtime_data
    add([ImageLevel(r, n, key, key, "tune") for n in r.ids for key in SLIDERS])


class ImageLevel(Camera, NumberEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 0
    _attr_native_max_value = 255
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX

    @property
    def native_value(self):
        return self.info.get("image", {}).get(self.key)

    @property
    def available(self):
        return (
            super().available
            and self.native_value is not None
            and 0 <= self.native_value <= 255
        )

    async def async_set_native_value(self, value):
        r = self.coordinator
        async with r.lock:
            if not self.available:
                raise HomeAssistantError("Camera unavailable")
            image = self.info["image"]
            try:
                await r.hass.async_add_executor_job(
                    set_image,
                    r.client,
                    self.n,
                    self.channel["_identity"],
                    self.key,
                    value,
                    dict(image),
                )
            except ERRORS:
                r.cycle = 0
                raise HomeAssistantError(
                    "Image setting unconfirmed. Refresh settings before retrying."
                ) from None
            image[self.key] = int(value)
            r.async_update_listeners()
