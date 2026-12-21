"""Read and update only the selected physical port's extended transmission mode."""

from .api import RecorderError


def _basic(client, n):
    data = client.request(f"Channels/{n}/System/BasicInfo")
    flag = data.get("LongHaulEnabled")
    if type(flag) is not int or flag not in (0, 1) or data.get("AddType") != 1:
        raise RecorderError("No extended transmission control on this port")
    return data


def read_modes(client, ports):
    states = {}
    for n in ports:
        try:
            states[n] = bool(_basic(client, n)["LongHaulEnabled"])
        except (RecorderError, AttributeError, TypeError, KeyError):
            continue
    return states


def change_mode(client, n, enabled):
    if not client.channels().get(n, {}).get("physical_port"):
        raise RecorderError("No physical PoE port")
    current = _basic(client, n)
    if current["LongHaulEnabled"] == int(enabled):
        return
    required = {
        "AccessProtocol",
        "AddressType",
        "Address",
        "Port",
        "RemoteIndex",
        "LoginName",
        "LongHaulEnabled",
        "AddType",
    }
    if set(current) != required or not current["Address"]:
        raise RecorderError("Unsupported channel configuration")
    client.request(
        f"Channels/{n}/System/BasicInfo", dict(current, LongHaulEnabled=int(enabled))
    )
    if _basic(client, n)["LongHaulEnabled"] != int(enabled):
        raise RecorderError("Extended transmission was not confirmed")
