from unittest.mock import Mock, call

import pytest

from custom_components.hiseeu_nvr.api import RecorderError
from custom_components.hiseeu_nvr.checks import describe, indexed_seconds, summarize
from custom_components.hiseeu_nvr.transmission import change_mode, read_modes


@pytest.fixture
def basic():
    return {
        "AccessProtocol": 2,
        "AddressType": 0,
        "Address": "192.0.2.2",
        "Port": 80,
        "RemoteIndex": 1,
        "LoginName": "example",
        "LongHaulEnabled": 0,
        "AddType": 1,
    }


def test_switch_preserves_channel(basic):
    client = Mock()
    client.channels.return_value = {2: {"physical_port": True}}
    updated = dict(basic, LongHaulEnabled=1)
    client.request.side_effect = [basic, {}, updated]
    change_mode(client, 2, True)
    path = "Channels/2/System/BasicInfo"
    assert client.request.call_args_list == [
        call(path),
        call(path, updated),
        call(path),
    ]
    assert basic["LongHaulEnabled"] == 0


@pytest.mark.parametrize(
    "patch",
    [{"LongHaulEnabled": 3}, {"AddType": 0}, {"Password": "redact"}, {"Address": ""}],
)
def test_reject_unsupported(basic, patch):
    client = Mock()
    client.channels.return_value = {2: {"physical_port": True}}
    client.request.return_value = basic | patch
    with pytest.raises(RecorderError):
        change_mode(client, 2, True)
    assert client.request.call_count == 1


def test_partial_read_and_stale_write(basic):
    client = Mock()
    client.request.side_effect = [RecorderError(), basic, basic, {}, basic]
    assert read_modes(client, [1, 2]) == {2: False}
    client.channels.return_value = {2: {"physical_port": True}}
    with pytest.raises(RecorderError):
        change_mode(client, 2, True)
    with pytest.raises(RecorderError):
        change_mode(client, 3, True)


def test_report():
    client = Mock()
    client.request.return_value = {
        "Nums": 2,
        "RecordInfos": [{"Begin": 90, "End": 140}, {"Begin": 152, "End": 200}],
    }
    assert indexed_seconds(client, 3, 100, 200) == 12
    client.request.side_effect = RecorderError()
    assert indexed_seconds(client, 3, 100, 200) is None
    assert summarize([0, 1, 1.5]) == {
        "samples": 3,
        "min_w": 0,
        "max_w": 1.5,
        "zeros": 1,
    }
    assert "offline" in describe(1, {"name": "Unused", "online": False})
    row = {
        "name": "Test",
        "online": True,
        "startup_s": None,
        "missing_s": None,
        "detector_ready": False,
    }
    assert "decode failed" in describe(2, row)
    assert "index unavailable" in describe(2, row)
