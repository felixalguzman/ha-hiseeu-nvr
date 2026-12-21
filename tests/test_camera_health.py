import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from custom_components.hiseeu_nvr import Recorder
from custom_components.hiseeu_nvr.api import Client, RecorderError
from custom_components.hiseeu_nvr.binary_sensor import CameraFlag
from custom_components.hiseeu_nvr.button import FirmwareCheck
from custom_components.hiseeu_nvr.camera_health import (
    hardware,
    mismatch,
    resolution,
    set_image,
    updates,
)
from custom_components.hiseeu_nvr.number import ImageLevel
from custom_components.hiseeu_nvr.sensor import CameraDetail
from custom_components.hiseeu_nvr.switch import WeeklyFirmware

IMAGE = {
    "Brightness": 128,
    "Contrast": 110,
    "Saturation": 115,
    "Sharpness": 102,
    "ImageRotation": 4,
}


@pytest.fixture
def client():
    c = MagicMock()
    c.channels.return_value = {
        2: {"online": True, "_identity": "camera"},
        3: {"online": True, "_identity": "other"},
    }
    return c


def test_update_read_filters_and_orders(client):
    client.request.return_value = {
        "UpgradeInfos": [
            {"ID": 3, "HasNewVersion": 1, "NewFirmwareVersion": " v2 "},
            {"ID": 2, "HasNewVersion": 0},
            {"ID": 1, "HasNewVersion": 1},
        ]
    }
    result = updates(client, {2: "camera", 3: "other", 7: "offline"})
    client.request.assert_called_once_with(
        "Channels/System/UpgradeInfos", {"Channels": [2, 3]}
    )
    assert result == {
        2: {"available": False, "version": None},
        3: {"available": True, "version": "v2"},
    }


def test_unknown_and_changed(client):
    assert updates(client, {2: "other"}) == {}
    client.request.assert_not_called()
    client.request.return_value = {"UpgradeInfos": [{"ID": 2, "HasNewVersion": 42}]}
    assert updates(client, {2: "camera"}) == {}
    client.request.return_value = {"UpgradeInfos": [{"ID": 2, "HasNewVersion": 0}] * 2}
    with pytest.raises(RecorderError):
        updates(client, {2: "camera"})


def test_hardware_privacy(client):
    client.request.return_value = {
        "IPCDeviceInfos": [
            {
                "ID": 2,
                "DevStatus": 1,
                "UbootVersion": " boot ",
                "HardewareID": "private",
                "SerialNumber": "sensitive",
                "AccessProtocol": 2,
            },
            {"ID": 3, "DevStatus": 1, "HardewareID": ""},
        ]
    }
    out = hardware(client)
    assert out[2]["bootloader"] == "boot" and out[2]["check_supported"]
    assert out[3]["hardware_fingerprint"] is None
    assert "private" not in str(out) and "sensitive" not in str(out)
    client.request.side_effect = RecorderError()
    assert hardware(client) == {}


@pytest.mark.parametrize("field", ["Contrast", "Brightness", "Saturation", "Sharpness"])
def test_one_slider_preserves_orientation_and_unknowns(client, field):
    raw = {**IMAGE, "Unrelated": 123}
    new = {**raw, field: 130}
    client.request.side_effect = [raw, {}, new]
    set_image(client, 2, "camera", field, 130, IMAGE)
    assert client.request.call_count == 3
    assert client.request.call_args_list[1].args == ("Channels/2/Image/Enhance", new)
    assert new["ImageRotation"] == 4


@pytest.mark.parametrize(
    "key,value",
    [
        ("ImageRotation", 1),
        ("Brightness", -1),
        ("Contrast", 256),
        ("Saturation", 0.5),
        ("Sharpness", float("nan")),
    ],
)
def test_reject_invalid(client, key, value):
    with pytest.raises(RecorderError):
        set_image(client, 2, "camera", key, value, IMAGE)
    client.request.assert_not_called()


def test_guard_stale_camera_and_readback(client):
    with pytest.raises(RecorderError):
        set_image(client, 2, "different", "Brightness", 120, IMAGE)
    client.request.assert_not_called()
    client.request.return_value = {**IMAGE, "ImageRotation": 0}
    with pytest.raises(RecorderError):
        set_image(client, 2, "camera", "Brightness", 120, IMAGE)
    client.request.assert_called_once_with("Channels/2/Image/Enhance")
    client.request.side_effect = [IMAGE, {}, IMAGE]
    with pytest.raises(RecorderError):
        set_image(client, 2, "camera", "Brightness", 120, IMAGE)
    assert client.request.call_count == 4


def test_measurements():
    assert resolution({"recording": True, "width": 2304, "height": 1296}) == "2304×1296"
    assert resolution({"recording": False, "width": 640, "height": 360}) is None
    assert resolution({"recording": True, "width": 0, "height": 0}) is None
    assert mismatch(None, "H.265") is None
    assert mismatch("H.265", "H.264") is True
    assert mismatch("H.265", "H.265") is False
    metrics = {}
    with patch("av.open") as av:
        st = av.return_value.__enter__.return_value
        st.streams.video[0].codec_context.name = "hevc"
        st.decode.return_value = [
            SimpleNamespace(pts=i, width=1280, height=720) for i in (4, 5)
        ]
        assert Client("example.invalid", "test", "fake").probe(2, metrics) is not None
        assert metrics == {"decoded_codec": "H.265", "decoded_resolution": "1280×720"}


def fake(client):
    r = MagicMock()
    r.info = {"uid": "recorder", "model": "test", "firmware": "1"}
    r.data = {
        "identity": {2: {"changed": False}},
        "channels": client.channels(),
        "activity": {2: {"recording": True, "width": 640, "height": 360}},
        "features": {2: {"image": IMAGE.copy()}},
        "video": {2: {"main_resolution": "2304×1296"}},
        "hardware": {2: {"check_supported": True}},
        "firmware": {2: "v1"},
    }
    r.ids = [2]
    r.results = {}
    r.config_entry.options = {}
    r.config_entry.runtime_data = r
    r.last_update_success = True
    r._shutdown_requested = False
    r.firmware_lock = asyncio.Lock()
    r.lock = asyncio.Lock()
    r.client = client

    def save(entry, options):
        entry.options = options

    r.hass.config_entries.async_update_entry.side_effect = save

    async def execute(fn, *args):
        return fn(*args)

    r.hass.async_add_executor_job = execute
    return r


def test_orientation_and_resolution(client):
    r = fake(client)
    with patch("custom_components.hiseeu_nvr.persistent_notification") as p:
        Recorder.update_diagnostics(r, r.data, True)
        p.async_create.assert_not_called()
        assert r.data["activity"][2]["resolution_mismatch"]
        r.data["features"][2]["image"]["ImageRotation"] = 0
        Recorder.update_diagnostics(r, r.data, True)
        Recorder.update_diagnostics(r, r.data, True)
        p.async_create.assert_called_once()
        assert r.config_entry.options["rotation_history"] == {"camera": 0}


def test_entities_and_weekly_check(client):
    r = fake(client)
    flag = CameraFlag(r, 2, "firmware_update", "Firmware", "update")
    assert flag.is_on is None
    assert (
        CameraDetail(
            r, 2, "image_rotation", "Image rotation", "rotate-right"
        ).native_value
        == "90° clockwise"
    )
    assert ImageLevel(r, 2, "Contrast", "Contrast", "tune").available
    assert not WeeklyFirmware(r, None, "weekly", "Weekly", "update").is_on
    assert FirmwareCheck(r, None, "check", "Check", "update").available
    client.request.return_value = {
        "UpgradeInfos": [{"ID": 2, "HasNewVersion": 1, "NewFirmwareVersion": "v2"}]
    }
    with patch("custom_components.hiseeu_nvr.persistent_notification") as p:
        asyncio.run(Recorder.check_firmware(r, True))
        client.request.assert_not_called()
        r.config_entry.options["weekly_firmware"] = True
        assert asyncio.run(Recorder.check_firmware(r, True)) == 1
        assert flag.is_on and flag.extra_state_attributes["latest_offered"] == "v2"
        asyncio.run(Recorder.check_firmware(r, True))
        assert client.request.call_count == 1
        p.async_create.assert_called_once()
        r.data["firmware"][2] = "v2"
        assert flag.is_on is None
        client.request.side_effect = RecorderError()
        assert asyncio.run(Recorder.check_firmware(r)) == 0
        assert flag.is_on is None
