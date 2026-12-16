from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import probatio as vol
import pytest
from custom_components.hiseeu_nvr import Recorder
from custom_components.hiseeu_nvr.api import (
    AuthenticationError,
    Client,
    RecorderError,
    settings,
)
from custom_components.hiseeu_nvr.config_flow import schema
from probatio import to_field_list as convert


@pytest.fixture
def client():
    return Client("example.invalid", "tester", "fake")


@pytest.fixture
def video():
    return {
        "ID": 1,
        "StorageMode": 3,
        "VideoStreamInfos": [
            {
                "ID": i,
                "Enabled": 1,
                "VideoEncodeInfo": {
                    "Resolution": {"Width": w, "Height": h},
                    "EncodeFormat": 2,
                    "BitRate": b,
                    "FrameRate": 15,
                    "IFrameInterval": 60,
                    "ImageQuality": 9,
                },
            }
            for i, w, h, b in [(0, 2304, 1296, 2560), (1, 640, 360, 500)]
        ],
    }


def test_edit_preserves_unrelated_fields(client, video):
    client.request = MagicMock(return_value=deepcopy(video))
    old = settings(video)
    client.change(1, old, dict(old, preview_codec="H.264", main_interval=30))
    written = client.request.call_args.args[1]
    video["VideoStreamInfos"][0]["VideoEncodeInfo"]["IFrameInterval"] = 30
    video["VideoStreamInfos"][1]["VideoEncodeInfo"]["EncodeFormat"] = 1
    assert written == video


def test_stale_or_wrong_channel_never_writes(client, video):
    client.request = MagicMock(return_value=video)
    old = settings(video)
    for n, o in [(1, dict(old, main_bitrate=2048)), (2, old)]:
        with pytest.raises(RecorderError):
            client.change(n, o, dict(old, main_bitrate=4000))
    assert all(len(c.args) == 1 for c in client.request.call_args_list)


def test_caps(video):
    limits = [{"MinBitRate": 100, "MaxBitRate": 4000}]
    caps = {
        "EncodeFormat": [1, 2],
        "MainResCapabilities": limits,
        "AuxResCapabilities": limits,
        "MinIFrameInterval": 1,
        "MaxIFrameInterval": 400,
        "MainFrameRate": [10, 15, 20],
        "AuxFrameRate": [10, 15, 20],
    }
    form = schema(settings(video), caps)
    assert form({})["main_fps"] == 15
    for bad in [
        {"main_fps": 21},
        {"main_interval": 0},
        {"preview_bitrate": 5000},
        {"main_codec": "unknown"},
    ]:
        with pytest.raises(vol.Invalid):
            form(bad)
    assert len(convert(form)) == 8


def test_digest_refusal(client):
    with patch("requests.Session") as session:
        session.return_value.__enter__.return_value.request.return_value.status_code = (
            401
        )
        with pytest.raises(AuthenticationError):
            client.identify()


@pytest.mark.parametrize(
    ("pts", "healthy"), [([None, 1, 1], False), ([1, 2], True), ([], False)]
)
def test_frozen_frame(client, pts, healthy):
    with patch("av.open") as mocked:
        mocked.return_value.__enter__.return_value.decode.return_value = [
            SimpleNamespace(pts=p) for p in pts
        ]
        assert (client.probe(1) is not None) == healthy


def test_alert_debounce_and_recovery():
    from collections import defaultdict

    r = SimpleNamespace(
        failures=defaultdict(int),
        info={"uid": "test"},
        _cleared=set(),
        hass=MagicMock(),
    )
    with patch("custom_components.hiseeu_nvr.persistent_notification") as notify:
        Recorder.check(r, "stream", False, "offline")
        notify.async_create.assert_not_called()
        Recorder.check(r, "stream", False, "offline")
        Recorder.check(r, "stream", False, "offline")
        notify.async_create.assert_called_once()
        Recorder.check(r, "stream", True, "")
        notify.async_dismiss.assert_called_once()


def test_drive_states():
    from custom_components.hiseeu_nvr.sensor import drive_state

    assert drive_state({}) == "No disk"
    assert drive_state({"1": 3}) == "Running"
    assert drive_state({"1": 3, "2": 5}) == "Abnormal"
    assert drive_state({"1": 99}) == "Unrecognized"
