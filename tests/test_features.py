from copy import deepcopy
from unittest.mock import Mock, call

import pytest

from custom_components.hiseeu_nvr.api import RecorderError, fingerprint
from custom_components.hiseeu_nvr.features import (
    control,
    detector,
    identities,
    inventory,
    presets,
    rule,
)


def row(token):
    return {"online": True, "_identity": token}


def test_move():
    known, current = identities({1: row("a"), 2: row("b")}, {})
    assert not current[2]["changed"]
    saved, current = identities({1: row("b"), 3: row("a"), 4: row(None)}, known)
    assert saved == known
    assert current[1] == {"changed": True, "previous_channel": 2}
    assert current[3]["changed"] and 4 not in current


def test_mac():
    def token(mac):
        return fingerprint("host", {"AddressInfo": {"MAC": mac}})

    assert token("AA:BB:CC:DD:EE:FF") == token("aa-bb-cc-dd-ee-ff")
    assert token("00:00:00:00:00:00") is None and token("malformed") is None
    assert token("AA:BB:CC:DD:EE:FF") and "AA:" not in token("AA:BB:CC:DD:EE:FF")


def test_config():
    f = {
        "line": rule(
            {
                "Rule": {"Enabled": 1},
                "Areas": {
                    "LineInfoList": [
                        {
                            "ID": 1,
                            "Enabled": 0,
                            "DetectTargetList": [{"Type": 2, "Enabled": 1}],
                        }
                    ]
                },
            },
            "LineInfoList",
        )
    }
    assert detector(f, False) == "NVR configured"
    f["line"]["enabled"] = 0
    assert detector(f, False) is None
    f["intrusion"] = f["line"]
    assert detector(f, False) == "Check NVR rules"
    assert detector(f, True) == "Local"


def test_optional_failure():
    c = Mock()
    c.request.side_effect = RecorderError()
    data = inventory(c, [1])
    assert data["shield"] == {} and "tracking" not in data["features"][1]


@pytest.fixture
def client():
    c = Mock()
    c.channels.return_value = {2: row("a")}
    return c


def test_wrong_camera(client):
    with pytest.raises(RecorderError):
        control(client, 2, "b", "tracking", True)
    client.request.assert_not_called()


def test_preset(client):
    client.request.return_value = {
        "Nums": 1,
        "PresetInfos": [{"ID": 3, "Name": "Gate"}],
    }
    with pytest.raises(RecorderError):
        control(client, 2, "a", "preset", ("3", "Old"))
    assert client.request.call_count == 1
    control(client, 2, "a", "preset", ("3", "Gate"))
    client.request.assert_called_with("Channels/2/PTZ/Presets/3/Goto", empty_put=True)
    with pytest.raises(RecorderError):
        presets({"Nums": 2})


@pytest.mark.parametrize("success", [True, False])
def test_tracking(client, success):
    caps = {
        "ObjTrack": {
            "IsSupport": 1,
            "OverAll": {"TrackTimeMin": 1, "TrackTimeMax": 300},
        }
    }
    old = {
        "Rule": {"Rule": {"Enabled": 0, "OverAll": {"TrackTime": 0}, "Mode": 1}},
        "WeekPlan": [1],
        "LinkageActions": [{"example": 2}],
    }
    new = deepcopy(old)
    new["Rule"]["Rule"].update(Enabled=1, OverAll={"TrackTime": 30})
    client.request.side_effect = [caps, deepcopy(old), {}, new if success else old]
    if success:
        assert control(client, 2, "a", "tracking", True)["tracking"]
    else:
        with pytest.raises(RecorderError):
            control(client, 2, "a", "tracking", True)
    assert client.request.call_args_list[2] == call("Channels/2/Smart/ObjTrack", new)


def test_entity_states_and_lockout():
    from custom_components.hiseeu_nvr.controls import (
        Accept,
        Changed,
        Diagnostics,
        Recall,
        Shield,
        Tracking,
    )

    r = Mock()
    r.last_update_success = True
    r.info = {"uid": "demo", "model": "example", "firmware": "1"}
    r.config_entry.options = {"local_people": ["2"]}
    r.data = {
        "channels": {2: row("a")},
        "firmware": {},
        "features": {2: {"tracking": False, "presets": {"1": "Gate"}}},
        "identity": {2: {"changed": False}},
        "shield": {"Enabled": 0},
    }
    args = (r, 2, "key", "label", "camera")
    track = Tracking(*args)
    recall = Recall(r, 2, "1")
    accept = Accept(*args)
    config = Diagnostics(*args)
    changed = Changed(*args)
    assert Shield(r, None, "shield", "Alarm", "bell").is_on is False
    assert track.available and track.is_on is False and recall.available
    assert not accept.available and not changed.is_on and config.native_value == "Local"
    r.data["identity"][2]["changed"] = True
    assert (
        accept.available and changed.is_on and config.native_value == "Camera changed"
    )
    assert not track.available and not recall.available
