import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
import requests

from custom_components.hiseeu_nvr.power import PowerMeter, parse_power
from custom_components.hiseeu_nvr.sensor import PowerReading


@pytest.fixture
def report():
    return {
        "success": True,
        "code": 0,
        "u32TotalPower": 75000,
        "u32IdlePower": 73230,
        "u32NetPortNums": 2,
        "astNnetPortList": [
            {"u32PortIndex": 1, "bHasPower": 1, "u32PowerValue": 1770},
            {"u32PortIndex": 0, "bHasPower": 1, "u32PowerValue": 0},
        ],
    }


def test_meter(report):
    assert parse_power(report) == {
        "budget": 75,
        "used": 1.77,
        "remaining": 73.23,
        "ports": {1: 0, 2: 1.77},
    }
    report["astNnetPortList"][1]["bHasPower"] = 0
    assert parse_power(report)["ports"][1] is None


@pytest.mark.parametrize(
    "bad",
    [
        {"success": False},
        {"code": 1},
        {"u32IdlePower": 80000},
        {"u32NetPortNums": 1},
    ],
)
def test_invalid_reports(report, bad):
    with pytest.raises(ValueError):
        parse_power(report | bad)


@pytest.mark.parametrize(
    "bad",
    [
        {"u32PortIndex": 0},
        {"u32PortIndex": 2},
        {"u32PowerValue": -1},
        {"u32PowerValue": True},
    ],
)
def test_invalid_port(report, bad):
    report["astNnetPortList"][0].update(bad)
    with pytest.raises(ValueError):
        parse_power(report)


def test_sensor_values(report):
    r = SimpleNamespace(
        data={"power": parse_power(report), "channels": {2: {}}, "firmware": {}},
        info={"uid": "test", "model": "x", "firmware": "1"},
        ids=[2],
        last_update_success=True,
    )
    for port, watts in [(1, 0), (2, 1.77), (None, 75)]:
        sensor = PowerReading(r, "ports" if port else "budget", "test", port)
        assert sensor.available and sensor.native_value == watts
        assert sensor.native_unit_of_measurement == "W"
        r.data["power"] = None
        assert not sensor.available and sensor.native_value is None
        r.data["power"] = parse_power(report)


def test_authenticated_query(report):
    meter = PowerMeter("example.invalid", "example", "fake")
    login = Mock(
        history=[
            SimpleNamespace(
                headers={"WWW-Authenticate": 'Digest nonce="example-session"'}
            )
        ]
    )
    login.json.return_value = {"Response": {"ResponseCode": 0}}
    response = Mock()
    response.json.return_value = report
    with patch.object(
        meter, "_request", side_effect=[login, response, response, None]
    ) as req:
        assert meter.read() == meter.read() == parse_power(report)
        payload = json.loads(req.call_args_list[1].kwargs["data"].removeprefix("json="))
        assert payload == {
            "cmd": 187,
            "szUserName": "example",
            "u32UserLoginHandle": "example-session",
        }
        meter.close()
        assert meter.handle is None


def test_backoff():
    meter = PowerMeter("example.invalid", "example", "fake")
    with patch.object(meter, "_request", side_effect=requests.Timeout()) as req:
        assert meter.read() is None and meter.read() is None
        assert req.call_count == 1


def test_expired_session(report):
    meter = PowerMeter("example.invalid", "example", "fake")
    meter.handle = "expired"
    login = Mock(
        history=[SimpleNamespace(headers={"WWW-Authenticate": 'Digest nonce="new"'})]
    )
    login.json.return_value = {"Response": {"ResponseCode": 0}}
    response = Mock()
    response.json.return_value = report
    with patch.object(
        meter, "_request", side_effect=[ValueError(), None, login, response]
    ):
        assert meter.read() == parse_power(report)
        assert meter.handle == "new"


def test_power_alert_requires_two_valid_zero_samples():
    import asyncio
    from collections import defaultdict
    from unittest.mock import AsyncMock

    from custom_components.hiseeu_nvr import Recorder

    r = SimpleNamespace(
        power_lock=asyncio.Lock(),
        _shutdown_requested=False,
        hass=SimpleNamespace(async_add_executor_job=AsyncMock()),
        meter=Mock(),
        ports=[1, 2],
        data={},
        powered=set(),
        failures=defaultdict(int),
        _cleared=set(),
        info={"uid": "test"},
        async_update_listeners=Mock(),
    )
    r.check = lambda *args: Recorder.check(r, *args)

    async def poll(watts):
        r.hass.async_add_executor_job.return_value = (
            None if watts is None else {"ports": {1: 0, 2: watts}}
        )
        await Recorder.poll_power(r, None)

    with patch("custom_components.hiseeu_nvr.persistent_notification") as alerts:
        for value in (0, 0, 1.7, 0, None, 0):
            asyncio.run(poll(value))
        alerts.async_create.assert_not_called()
        asyncio.run(poll(0))
        alerts.async_create.assert_called_once()
        alerts.async_dismiss.reset_mock()
        asyncio.run(poll(1.5))
        alerts.async_dismiss.assert_called_once()
