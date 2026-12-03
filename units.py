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

Each unit also remembers who it was (machine name / product id) when first used, so an
address that later starts answering as a different box (DHCP reassignment) is refused
instead of silently receiving commands.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable


class NoUnitError(ValueError):
    """No usable TriCaster is selected. A ValueError so the server reports it as plain text."""


# ---------------------------------------------------------------------------
# Addresses and names
# ---------------------------------------------------------------------------

def parse_spec(spec: str) -> tuple[str, int]:
    """'10.0.0.5', '10.0.0.5:8080', 'studio.local', '[::1]:80' -> (host, port)."""
    spec = (spec or "").strip()
    if not spec:
        raise ValueError("Empty TriCaster address.")
    if "://" in spec or "/" in spec or any(c.isspace() for c in spec):
        raise ValueError(f"Expected host or host:port, not {spec!r}.")
    host, port = spec, 80
    if spec.startswith("["):  # [v6] or [v6]:port
        close = spec.find("]")
        if close == -1:
            raise ValueError(f"Unbalanced '[' in {spec!r}.")
        host, rest = spec[1:close], spec[close + 1:]
        if rest:
            if not rest.startswith(":") or not rest[1:].isdigit():
                raise ValueError(f"Bad port in {spec!r}.")
            port = int(rest[1:])
    elif spec.count(":") == 1:
        host, _, p = spec.partition(":")
        if not p.isdigit():
            raise ValueError(f"Bad port in {spec!r}.")
        port = int(p)
    # more than one ':' with no brackets is a bare IPv6 address: no port
    if not host:
        raise ValueError(f"Missing host in {spec!r}.")
    if not 1 <= port <= 65535:
        raise ValueError(f"Port {port} is out of range (1-65535).")
    return host, port


def _fmt(host: str, port: int) -> str:
    h = f"[{host}]" if ":" in host else host
    return h if port == 80 else f"{h}:{port}"


_NAME_MAX = 40


def sanitize_name(raw: str) -> str:
    name = re.sub(r"[^a-z0-9._-]+", "-", (raw or "").strip().lower()).strip("-")[:_NAME_MAX].strip("-")
    return name or "tricaster"


def _address_like(name: str) -> bool:
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return bool(re.fullmatch(r"[\d.]+(:\d+)?", name))


def is_private_host(host: str) -> bool:
    """True if `host` is (or resolves only to) a private, loopback or link-local address.
    Used so the model cannot aim this server at the public internet."""
    try:
        ips = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            ips = {ipaddress.ip_address(i[4][0]) for i in socket.getaddrinfo(host, None)}
        except (OSError, ValueError):
            return False
    return bool(ips) and all(a.is_private or a.is_loopback or a.is_link_local for a in ips)


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

class Registry:
    def __init__(self, environ=None, state_file: Path | None = None):
        env = os.environ if environ is None else environ
        self.state_file = state_file
        self.units: dict[str, tuple[str, int]] = {}
        self.identity: dict[str, str] = {}
        self.active: str | None = None
        self.from_env: set[str] = set()
        self.config_error: str | None = None

        try:
            for part in filter(None, (p.strip() for p in env.get("TRICASTER_UNITS", "").split(","))):
                name, sep, spec = part.partition("=")
                if not sep:
                    raise ValueError(f"TRICASTER_UNITS entries must look like name=host[:port], got {part!r}")
                key = sanitize_name(name)
                self.units[key] = parse_spec(spec)
                self.from_env.add(key)
            if env.get("TRICASTER_HOST") and "default" not in self.units:
                host, spec_port = parse_spec(env["TRICASTER_HOST"])
                port = spec_port
                if env.get("TRICASTER_PORT") and ":" not in env["TRICASTER_HOST"]:
                    if not env["TRICASTER_PORT"].isdigit() or not 1 <= int(env["TRICASTER_PORT"]) <= 65535:
                        raise ValueError(f"TRICASTER_PORT must be 1-65535, got {env['TRICASTER_PORT']!r}")
                    port = int(env["TRICASTER_PORT"])
                self.units["default"] = (host, port)
                self.from_env.add("default")
        except ValueError as e:
            self.config_error = f"Configuration problem: {e}"

        saved = self._read_state()
        for name, spec in saved["units"].items():
            self.units.setdefault(name, spec)
        self.identity.update(saved["identity"])

        wanted = env.get("TRICASTER_DEFAULT")
        if wanted:
            key = sanitize_name(wanted)
            if key in self.units:
                self.active = key
            else:
                known = ", ".join(sorted(self.units)) or "none"
                self.config_error = (
                    f"TRICASTER_DEFAULT={wanted!r} is not a known unit (known: {known}). "
                    "Fix the name or call use_tricaster."
                )
        elif len(self.from_env) == 1:
            self.active = next(iter(self.from_env))  # the config names exactly one unit
        elif saved["active"] in self.units:
            self.active = saved["active"]
        elif len(self.units) == 1:
            self.active = next(iter(self.units))

    # -- persistence -------------------------------------------------------------------
    def _read_state(self) -> dict:
        """Tolerant loader: anything malformed is ignored rather than crashing startup."""
        empty = {"units": {}, "identity": {}, "active": None}
        if not self.state_file:
            return empty
        try:
            raw = json.loads(Path(self.state_file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return empty
        if not isinstance(raw, dict):
            return empty
        out = dict(empty)
        if isinstance(raw.get("units"), dict):
            for name, spec in raw["units"].items():
                if not isinstance(spec, str):
                    continue
                try:
                    out["units"][sanitize_name(str(name))] = parse_spec(spec)
                except ValueError:
                    continue
        if isinstance(raw.get("identity"), dict):
            out["identity"] = {str(k): str(v) for k, v in raw["identity"].items() if isinstance(v, str)}
        if isinstance(raw.get("active"), str):
            out["active"] = raw["active"]
        return out

    def save(self) -> None:
        """Remember discovered units, identities and the selection. Atomic; never breaks a request."""
        if not self.state_file:
            return
        try:
            path = Path(self.state_file)
            data = {
                "units": {n: _fmt(*t) for n, t in self.units.items() if n not in self.from_env},
                "identity": self.identity,
                "active": self.active,
            }
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
                os.replace(tmp, path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except OSError:
            pass

    # -- use ---------------------------------------------------------------------------
    def target(self) -> tuple[str, int]:
        if self.active and self.active in self.units:
            return self.units[self.active]
        prefix = f"{self.config_error} " if self.config_error else ""
        if not self.units:
            raise NoUnitError(
                prefix + "No TriCaster is configured. Run find_tricasters to scan the network, "
                "or use_tricaster with an address (e.g. 10.10.13.128), or set TRICASTER_HOST / "
                "TRICASTER_UNITS in the MCP server's environment. Nothing was sent."
            )
        raise NoUnitError(
            prefix + f"Several TriCasters are known ({', '.join(sorted(self.units))}) and none is selected. "
            "Call use_tricaster with one of them. Nothing was sent."
        )

    def add(self, name: str, host: str, port: int = 80) -> str:
        """Register a unit; return the (de-duplicated) name it was stored under.
        Names come from the device (untrusted), so they may never look like an address:
        that would let one box shadow another in resolve()."""
        base = name = sanitize_name(name)
        if _address_like(base):
            base = name = f"unit-{base}"
        n = 2
        while name in self.units and self.units[name] != (host, port):
            name, n = f"{base}-{n}", n + 1
        self.units[name] = (host, port)
        return name

    def resolve(self, ref: str) -> tuple[str | None, str, int]:
        """A configured name, or a host[:port]. Returns (name-or-None, host, port)."""
        key = sanitize_name(ref)
        if key in self.units and not _address_like(key):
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
        self.config_error = None
        self.save()

    # -- identity ----------------------------------------------------------------------
    def check_identity(self, name: str | None, ident: str | None) -> None:
        """First sight of a unit records who it is; later, a different answer is refused."""
        if not name or not ident:
            return
        known = self.identity.get(name)
        if known is None:
            self.identity[name] = ident
            self.save()
        elif known != ident:
            host, port = self.units.get(name, ("?", 80))
            raise ValueError(
                f"{_fmt(host, port)} now answers as '{ident}', but unit '{name}' was '{known}'. "
                "The unit may have changed address. Check it, then run use_tricaster on the new "
                "address (or find_tricasters). Nothing was sent."
            )

    def set_identity(self, name: str, ident: str | None) -> None:
        if name and ident:
            self.identity[name] = ident

    def describe(self) -> str:
        warn = f"\n! {self.config_error}" if self.config_error else ""
        if not self.units:
            return "No TriCasters known yet. Run find_tricasters, or use_tricaster with an address." + warn
        rows = [
            f"{'*' if n == self.active else ' '} {n:<22} {_fmt(*t)}"
            + ("   (from environment)" if n in self.from_env else "")
            for n, t in sorted(self.units.items())
        ]
        return "Known TriCasters (* = selected):\n" + "\n".join(rows) + warn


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


MAX_HOSTS = 1024  # never sweep more than a /22 worth of addresses in one go


def hosts_in(networks: list[ipaddress.IPv4Network]) -> list[str]:
    """All hosts of explicitly requested networks; refuses non-private or oversized requests."""
    for n in networks:
        if not (n.is_private or n.is_loopback or n.is_link_local):
            raise ValueError(f"Refusing to scan {n}: only private networks may be scanned.")
    total = sum(n.num_addresses for n in networks)
    if total > MAX_HOSTS:
        raise ValueError(f"Refusing to scan {total} addresses (limit {MAX_HOSTS}); use a smaller subnet.")
    return [str(h) for n in networks for h in n.hosts()]


def budgeted_hosts(networks: list[ipaddress.IPv4Network]) -> tuple[list[str], list[ipaddress.IPv4Network]]:
    """For the automatic scan: take networks in order until the budget is used up.
    Returns (hosts, networks that did not fit)."""
    hosts: list[str] = []
    skipped: list[ipaddress.IPv4Network] = []
    for n in networks:
        if len(hosts) + n.num_addresses <= MAX_HOSTS:
            hosts.extend(str(h) for h in n.hosts())
        else:
            skipped.append(n)
    return hosts, skipped


def _host_key(h: str):
    try:
        a = ipaddress.ip_address(h)
        return (a.version, int(a))
    except ValueError:
        return (9, 0)


def scan(
    hosts: list[str],
    probe: Callable[[str], dict | None],
    workers: int = 64,
) -> list[dict]:
    """Run `probe` over `hosts` in parallel; keep the ones that identify as a TriCaster."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        found = [r for r in pool.map(probe, hosts) if r]
    return sorted(found, key=lambda r: _host_key(r["host"]))
