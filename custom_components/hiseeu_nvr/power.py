"""Optional read-only metering from the Y-series Network Port Status page."""

import json
from time import monotonic
from urllib.parse import quote

import requests
from requests.auth import HTTPDigestAuth
from requests.utils import parse_dict_header


def parse_power(data):
    """Convert milliwatts to watts. Reject partial replies and ambiguous ports."""
    if data["success"] is not True or data["code"] != 0:
        raise ValueError
    count, rows = data["u32NetPortNums"], data["astNnetPortList"]
    total, idle = data["u32TotalPower"], data["u32IdlePower"]
    if (
        type(count) is not int
        or not 1 <= count <= 64
        or not isinstance(rows, list)
        or len(rows) != count
        or type(total) is not int
        or type(idle) is not int
        or total <= 0
        or not 0 <= idle <= total
    ):
        raise ValueError
    ports = {}
    for row in rows:
        index, mw = row["u32PortIndex"], row["u32PowerValue"]
        if (
            type(index) is not int
            or not 0 <= index < count
            or index + 1 in ports
            or type(mw) is not int
            or not 0 <= mw <= total
        ):
            raise ValueError
        ports[index + 1] = mw / 1000 if row["bHasPower"] == 1 else None
    return {
        "budget": total / 1000,
        "remaining": idle / 1000,
        "used": (total - idle) / 1000,
        "ports": ports,
    }


class PowerMeter:
    """Use a separate Digest login. Keep its handle private and reuse it between polls."""

    def __init__(self, host, username, password):
        self.base = f"http://{host}"
        self.auth = HTTPDigestAuth(username, password)
        self.handle = None
        self.retry_at = 0

    def _request(self, method, path, **kwargs):
        with requests.Session() as session:
            session.trust_env = False
            response = session.request(
                method,
                self.base + path,
                auth=self.auth,
                timeout=(3, 5),
                allow_redirects=False,
                **kwargs,
            )
            if response.status_code != 200:
                raise ValueError
            return response

    def close(self):
        if self.handle is not None:
            self.handle = None
            try:
                self._request("PUT", "/LAPI/V1.0/System/Security/Logout")
            except (requests.RequestException, ValueError):
                pass

    def read(self, *, reconnect=True):
        if monotonic() < self.retry_at:
            return None
        reused = self.handle is not None
        try:
            if not reused:
                self.auth = HTTPDigestAuth(self.auth.username, self.auth.password)
                login = self._request("PUT", "/LAPI/V1.0/System/Security/Login")
                if login.json()["Response"]["ResponseCode"] != 0 or not login.history:
                    raise ValueError
                challenge = login.history[-1].headers["WWW-Authenticate"]
                self.handle = parse_dict_header(challenge.partition(" ")[2])["nonce"]
            payload = {
                "cmd": 187,
                "szUserName": quote(self.auth.username, safe=""),
                "u32UserLoginHandle": self.handle,
            }
            response = self._request(
                "POST",
                "/cgi-bin/main-cgi",
                data="json=" + json.dumps(payload, separators=(",", ":")),
                headers={
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"
                },
            )
            return parse_power(response.json())
        except (
            requests.RequestException,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            IndexError,
        ):
            # Optional CGI failures must never disable recording and stream monitoring.
            self.close()
            if reused and reconnect:
                return self.read(reconnect=False)
            self.retry_at = monotonic() + 300
            return None
