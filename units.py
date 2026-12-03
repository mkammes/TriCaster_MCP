"""
Which TriCaster(s) the MCP server talks to.

The address is the one thing a TriCaster cannot tell us about itself, so it has to
come from somewhere. Sources, in order of precedence:

  1. TRICASTER_UNITS   "mini=10.10.13.128,tc2=10.10.13.113:80"   (several named units)
  2. TRICASTER_HOST    "10.10.13.128"  (+ TRICASTER_PORT)        (one unit, named "default")
  3. A state file remembering units found by find_tricasters and the last one selected

There is deliberately no built-in default address. With several units and nothing
selected, requests are refused rather than sent to a guess: control commands change
what is on air, so picking the wrong unit is not a harmless mistake.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable


class NoUnitError(ValueError):
    """No TriCaster is selected. A ValueError so the server reports it as plain text."""


def parse_spec(spec: str) -> tuple[str, int]:
    """'10.0.0.5' or '10.0.0.5:8080' -> (host, port)."""
    spec = spec.strip()
    if not spec:
        raise ValueError("Empty TriCaster address.")
    host, sep, port = spec.rpartition(":")
    if sep and port.isdigit() and not host.endswith(":"):
        return host, int(port)
    return spec, 80


def _fmt(host: str, port: int) -> str:
    return host if port == 80 else f"{host}:{port}"


def sanitize_name(raw: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", raw.strip().lower()).strip("-") or "tricaster"


class Registry:
    def __init__(self, environ=None, state_file: Path | None = None):
        env = os.environ if environ is None else environ
        self.state_file = state_file
        self.units: dict[str, tuple[str, int]] = {}
        self.active: str | None = None
        self.from_env: set[str] = set()

        for part in filter(None, (p.strip() for p in env.get("TRICASTER_UNITS", "").split(","))):
            name, sep, spec = part.partition("=")
            if not sep:
                raise ValueError(f"TRICASTER_UNITS entries must look like name=host[:port], got {part!r}")
            self.units[sanitize_name(name)] = parse_spec(spec)
            self.from_env.add(sanitize_name(name))
        if env.get("TRICASTER_HOST") and "default" not in self.units:
            port = int(env.get("TRICASTER_PORT", "80"))
            host, spec_port = parse_spec(env["TRICASTER_HOST"])
            self.units["default"] = (host, port if spec_port == 80 else spec_port)
            self.from_env.add("default")

        saved_active = None
        saved = self._read_state()
        for name, spec in saved.get("units", {}).items():
            self.units.setdefault(name, parse_spec(spec))
        saved_active = saved.get("active")

        wanted = env.get("TRICASTER_DEFAULT")
        if wanted and sanitize_name(wanted) in self.units:
            self.active = sanitize_name(wanted)
        elif len(self.from_env) == 1:
            self.active = next(iter(self.from_env))  # the config names exactly one unit
        elif saved_active in self.units:
            self.active = saved_active
        elif len(self.units) == 1:
            self.active = next(iter(self.units))

    # -- persistence -------------------------------------------------------------------
    def _read_state(self) -> dict:
        if not self.state_file:
            return {}
        try:
            return json.loads(Path(self.state_file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save(self) -> None:
        """Remember discovered units and the selection. Never allowed to break a request."""
        if not self.state_file:
            return
        try:
            data = {
                "units": {n: _fmt(*t) for n, t in self.units.items() if n not in self.from_env},
                "active": self.active,
            }
            Path(self.state_file).write_text(json.dumps(data, indent=2), encoding="utf-8")
        except OSError:
            pass

    # -- use ---------------------------------------------------------------------------
    def target(self) -> tuple[str, int]:
        if self.active and self.active in self.units:
            return self.units[self.active]
        if not self.units:
            raise NoUnitError(
                "No TriCaster is configured. Run find_tricasters to scan the network, "
                "or use_tricaster with an address (e.g. 10.10.13.128), or set TRICASTER_HOST / "
                "TRICASTER_UNITS in the MCP server's environment. Nothing was sent."
            )
        raise NoUnitError(
            f"Several TriCasters are known ({', '.join(sorted(self.units))}) and none is selected. "
            "Call use_tricaster with one of them. Nothing was sent."
        )

    def add(self, name: str, host: str, port: int = 80) -> str:
        """Register a unit; return the (de-duplicated) name it was stored under."""
        base = name = sanitize_name(name)
        n = 2
        while name in self.units and self.units[name] != (host, port):
            name, n = f"{base}-{n}", n + 1
        self.units[name] = (host, port)
        return name

    def resolve(self, ref: str) -> tuple[str | None, str, int]:
        """A configured name, or a host[:port]. Returns (name-or-None, host, port)."""
        key = sanitize_name(ref)
        if key in self.units:
            return key, *self.units[key]
        host, port = parse_spec(ref)
        for name, t in self.units.items():
            if t == (host, port):
                return name, host, port
        return None, host, port

    def select(self, name: str) -> None:
        if name not in self.units:
            raise ValueError(f"Unknown unit {name!r}")
        self.active = name
        self.save()

    def describe(self) -> str:
        if not self.units:
            return "No TriCasters known yet. Run find_tricasters, or use_tricaster with an address."
        rows = [
            f"{'*' if n == self.active else ' '} {n:<22} {_fmt(*t)}"
            + ("   (from environment)" if n in self.from_env else "")
            for n, t in sorted(self.units.items())
        ]
        return "Known TriCasters (* = selected):\n" + "\n".join(rows)


# ---------------------------------------------------------------------------
# Network discovery
# ---------------------------------------------------------------------------

def local_networks() -> list[ipaddress.IPv4Network]:
    """The /24 around each of this machine's private IPv4 addresses."""
    ips: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:  # UDP connect() sends nothing; it only asks the OS which interface it would use
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    nets = set()
    for ip in ips:
        a = ipaddress.ip_address(ip)
        if a.is_private and not a.is_loopback and not a.is_link_local:
            nets.add(ipaddress.ip_network(f"{ip}/24", strict=False))
    return sorted(nets)


MAX_HOSTS = 1024  # refuse to sweep anything bigger than a /22


def hosts_in(networks: list[ipaddress.IPv4Network]) -> list[str]:
    total = sum(n.num_addresses for n in networks)
    if total > MAX_HOSTS:
        raise ValueError(f"Refusing to scan {total} addresses (limit {MAX_HOSTS}); use a smaller subnet.")
    return [str(h) for n in networks for h in n.hosts()]


def scan(
    hosts: list[str],
    probe: Callable[[str], dict | None],
    workers: int = 64,
) -> list[dict]:
    """Run `probe` over `hosts` in parallel; keep the ones that identify as a TriCaster."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        found = [r for r in pool.map(probe, hosts) if r]
    return sorted(found, key=lambda r: tuple(int(p) for p in r["host"].split(".")))
