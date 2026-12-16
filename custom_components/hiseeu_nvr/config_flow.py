"""Configure a local recorder and edit a single channel at a time."""

import asyncio
from ipaddress import IPv4Address

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from . import DOMAIN
from .api import AuthenticationError, Client, RecorderError, settings


class Flow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return Options()

    async def async_step_user(self, user_input=None):
        return await self.credentials(user_input, False)

    async def async_step_reconfigure(self, user_input=None):
        return await self.credentials(user_input, True)

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        return await self.credentials(user_input, True)

    async def credentials(self, values, existing):
        errors = {}
        step = "user"
        data = {}
        if existing:
            reauth = self.source == "reauth"
            entry = (
                self._get_reauth_entry() if reauth else self._get_reconfigure_entry()
            )
            step = "reauth_confirm" if reauth else "reconfigure"
            data = entry.data
        if values:
            try:
                ip = IPv4Address(values["host"])
                if (
                    not ip.is_private
                    or ip.is_loopback
                    or ip.is_link_local
                    or ip.is_unspecified
                    or ip.is_reserved
                ):
                    raise ValueError
                client = Client(**values)
                info = await self.hass.async_add_executor_job(client.identify)
                await self.hass.async_add_executor_job(client.channels)
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            except (RecorderError, KeyError, TypeError):
                errors["base"] = "cannot_connect"
            except ValueError:
                errors["host"] = "invalid_host"
            else:
                await self.async_set_unique_id(info["uid"])
                if existing:
                    self._abort_if_unique_id_mismatch()
                    return self.async_update_reload_and_abort(
                        entry, data_updates=values
                    )
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=info["model"], data=values)
        return self.async_show_form(
            step_id=step,
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required("host", default=data.get("host", "")): str,
                    vol.Required(
                        "username", default=data.get("username", "admin")
                    ): vol.All(str, vol.Length(min=1)),
                    vol.Required("password"): selector.TextSelector(
                        selector.TextSelectorConfig(
                            type=selector.TextSelectorType.PASSWORD
                        )
                    ),
                }
            ),
        )


def schema(original, caps):
    fields = {}
    for prefix, tag in (("main", "Main"), ("preview", "Aux")):
        limit = caps[tag + "ResCapabilities"][0]
        fields[vol.Required(prefix + "_codec", default=original[prefix + "_codec"])] = (
            vol.In(
                [
                    fmt
                    for i, fmt in [(1, "H.264"), (2, "H.265")]
                    if i in caps["EncodeFormat"]
                ]
            )
        )
        fields[
            vol.Required(prefix + "_bitrate", default=original[prefix + "_bitrate"])
        ] = vol.All(
            vol.Coerce(int), vol.Range(min=limit["MinBitRate"], max=limit["MaxBitRate"])
        )
        fields[vol.Required(prefix + "_fps", default=original[prefix + "_fps"])] = (
            vol.All(vol.Coerce(int), vol.In(caps[tag + "FrameRate"]))
        )
        fields[
            vol.Required(prefix + "_interval", default=original[prefix + "_interval"])
        ] = vol.All(
            vol.Coerce(int),
            vol.Range(min=caps["MinIFrameInterval"], max=caps["MaxIFrameInterval"]),
        )
    return vol.Schema(fields)


class Options(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        if not hasattr(self.config_entry, "runtime_data"):
            return self.async_abort(reason="unavailable")
        self.r = self.config_entry.runtime_data
        if user_input:
            self.local_channels = user_input.get("local_people", [])
            self.monitor = user_input["monitor"]
            self.n = int(user_input["channel"])
            if not self.n:
                return self.finish()
            try:
                run = self.hass.async_add_executor_job
                self.orig = settings(await run(self.r.client.video, self.n))
                caps = await run(
                    self.r.client.request,
                    f"Channels/{self.n}/Media/Video/Private/Capabilities",
                )
                if not caps.get("CanbeCfg"):
                    return self.async_abort(reason="unavailable")
                self.fields = schema(self.orig, caps)
            except (RecorderError, KeyError, IndexError, TypeError):
                return self.async_abort(reason="unavailable")
            return await self.async_step_encoder()
        choices = {"0": "Monitoring only"}
        choices.update(
            {
                str(n): self.r.channel_label(n)
                for n in self.r.ids
                if self.r.data["channels"].get(n, {}).get("online")
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        "monitor",
                        default=self.config_entry.options.get("monitor", True),
                    ): bool,
                    vol.Optional(
                        "local_people",
                        default=self.config_entry.options.get("local_people", []),
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            multiple=True,
                            options=[
                                {"value": str(n), "label": self.r.channel_label(n)}
                                for n in self.r.ids
                            ],
                        )
                    ),
                    vol.Required("channel", default="0"): vol.In(choices),
                }
            ),
        )

    def finish(self):
        if not self.monitor:
            self.r.results.clear()
            for n in self.r.ids:
                self.r.check(f"stream_{n}", True, "")
            self.r.async_update_listeners()
        return self.async_create_entry(
            title="",
            data={
                **self.config_entry.options,
                "monitor": self.monitor,
                "local_people": self.local_channels,
            },
        )

    async def async_step_encoder(self, user_input=None):
        if user_input:
            self.new = {**self.orig, **self.fields(user_input)}
            if self.new == self.orig:
                return self.finish()
            if self.new["main_codec"] != self.new["preview_codec"]:
                return self.async_show_form(
                    step_id="encoder",
                    data_schema=self.fields,
                    errors={"base": "mixed_codecs"},
                    description_placeholders={
                        "channel": str(self.n),
                        "resolution": self.orig["main_resolution"],
                    },
                )
            return await self.async_step_confirm()
        return self.async_show_form(
            step_id="encoder",
            data_schema=self.fields,
            description_placeholders={
                "channel": str(self.n),
                "resolution": self.orig["main_resolution"],
            },
        )

    async def async_step_confirm(self, user_input=None):
        if user_input and user_input["apply"]:
            run = self.hass.async_add_executor_job
            try:
                async with self.r.lock:
                    identity = await run(self.r.client.identify)
                    if identity["uid"] != self.r.info["uid"]:
                        return self.async_abort(reason="unavailable")
                    await run(self.r.client.change, self.n, self.orig, self.new)
                    for delay in (3, 5):
                        await asyncio.sleep(delay)
                        if settings(await run(self.r.client.video, self.n)) == self.new:
                            break
                    else:
                        return self.async_abort(reason="unverified")
            except (RecorderError, KeyError, TypeError):
                return self.async_abort(reason="unverified")
            finally:
                self.r.cycle = 0
                await self.r.async_request_refresh()
            return self.finish()
        diff = "\n".join(
            f"- {k.replace('_', ' ')} {self.orig[k]} → {v}"
            for k, v in self.new.items()
            if v != self.orig[k]
        )
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({vol.Required("apply", default=False): bool}),
            description_placeholders={"changes": diff, "channel": str(self.n)},
        )
