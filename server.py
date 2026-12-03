"""
TriCaster MCP Server
Controls a Vizrt TriCaster via its HTTP API (v1 shortcut/dictionary/trigger/datalink endpoints).

Reference: Vizrt Automation, Integration & Control User Guide v8-5
"""

import http.client
import xml.etree.ElementTree as ET
from urllib.parse import urlencode, quote
import ipaddress
import os
import re
import socket
import time
from pathlib import Path
import mcp.server.stdio
from mcp.server import Server
from mcp.types import Tool, TextContent

import discovery
import units

TIMEOUT = 5
DISCOVERY_TIMEOUT = 20  # shortcuts_config is ~250 KB
CAPS_TTL_SECONDS = 300
FAIL_TTL_SECONDS = 30       # after a failed discovery, don't retry for this long
STALE_MAX_SECONDS = 3600    # serve an old good discovery for up to this long while a refresh fails
STEP_TIMEOUTS = {"product": 4, "switcher": 6, "shortcuts": 12}  # seconds per discovery request
READBACK_DELAY = 0.5        # poll interval while waiting for a take to show up in the state
Z_DELTA_SCALE = 100  # position_z_delta_value moves Z by -value/100 (measured on a Mini S)
READBACK_TIMEOUT = 3.0  # give up waiting for a state change after this many seconds

# Which TriCaster to talk to: TRICASTER_UNITS / TRICASTER_HOST, or what find_tricasters /
# use_tricaster remembered. There is intentionally no built-in default address.
STATE_FILE = Path(os.environ.get("TRICASTER_STATE_FILE") or Path.home() / ".tricaster_mcp.json")
registry = units.Registry(state_file=STATE_FILE)


# ---------------------------------------------------------------------------
# Low-level HTTP helpers
# ---------------------------------------------------------------------------

def _get(path: str, timeout: float = TIMEOUT) -> str:
    """Send an HTTP GET to the TriCaster. Uses Connection: close to handle HTTP/1.0."""
    conn = http.client.HTTPConnection(*registry.target(), timeout=timeout)
    try:
        conn.request("GET", path, headers={"Connection": "close"})
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace").strip()
        return body
    finally:
        conn.close()


def _post(path: str, body: str) -> str:
    """Send an HTTP POST (XML shortcut) to the TriCaster."""
    conn = http.client.HTTPConnection(*registry.target(), timeout=TIMEOUT)
    try:
        encoded = body.encode("utf-8")
        headers = {
            "Content-Type": "text/xml",
            "Content-Length": str(len(encoded)),
            "Connection": "close",
        }
        conn.request("POST", path, body=encoded, headers=headers)
        resp = conn.getresponse()
        return resp.read().decode("utf-8", errors="replace").strip()
    finally:
        conn.close()


def shortcut(name: str, value: str | None = None, **kwargs) -> str:
    """Send a shortcut command via GET."""
    params = {"name": name}
    if value is not None:
        params["value"] = str(value)
    params.update({k: str(v) for k, v in kwargs.items()})
    return _get(f"/v1/shortcut?{urlencode(params)}")


def dictionary(key: str) -> str:
    """Read a state dictionary (XML) from the TriCaster."""
    return _get(f"/v1/dictionary?key={quote(key)}")


def trigger(name: str, value: str | None = None) -> str:
    """Send a trigger command."""
    params = {"name": name}
    if value is not None:
        params["value"] = str(value)
    return _get(f"/v1/trigger?{urlencode(params)}")


def datalink_set(key: str, value: str) -> str:
    """Set a DataLink key/value."""
    return _get(f"/v1/datalink?{urlencode({'key': key, 'value': value})}")


def datalink_get_all() -> str:
    """Get all current DataLink key/value pairs (XML)."""
    return _get("/v1/datalink")


# ---------------------------------------------------------------------------
# Finding and selecting TriCasters
# ---------------------------------------------------------------------------

def _clean(text, limit: int = 80) -> str:
    """Text that came from a device and is shown to the model: no control chars, bounded length."""
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(text)).strip()[:limit]


def _probe(host: str, port: int = 80, timeout: float = 1.5, connect_timeout: float | None = None) -> dict | None:
    """Ask host:port who it is via /v1/version. None unless it identifies as a TriCaster."""
    ct = timeout if connect_timeout is None else min(timeout, connect_timeout)
    try:
        socket.create_connection((host, port), timeout=ct).close()
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        try:
            conn.request("GET", "/v1/version", headers={"Connection": "close"})
            body = conn.getresponse().read(65536).decode("utf-8", errors="replace")  # bounded
        finally:
            conn.close()
        info = discovery.parse_version(body)
    except (OSError, ET.ParseError, http.client.HTTPException):
        return None
    if "product_model" not in info:
        return None
    return {"host": host, "port": port, **{k: _clean(v) for k, v in info.items()}}


def _unit_label(info: dict) -> str:
    return info.get("machine_name") or info.get("product_name") or "tricaster"


def _identity(info: dict) -> str | None:
    """Who a unit says it is; remembered so a reassigned address is noticed."""
    return info.get("machine_name") or info.get("product_id") or None


def _find_tricasters(subnet: str | None) -> str:
    skipped: list = []
    if subnet:
        net = ipaddress.ip_network(subnet, strict=False)
        if net.version != 4:
            raise ValueError("Only IPv4 subnets can be scanned.")
        nets = [net]
        hosts = units.hosts_in(nets)
    else:
        nets = units.local_networks()
        if not nets:
            raise ValueError("Could not work out this computer's network; pass subnet, e.g. '10.10.13.0/24'.")
        hosts, skipped = units.budgeted_hosts(nets)
        nets = [n for n in nets if n not in skipped]
    found = units.scan(hosts, lambda h: _probe(h, connect_timeout=0.6))
    scanned = ", ".join(str(n) for n in nets)
    note = (
        f"\nNot scanned (too many addresses for one sweep): {', '.join(str(n) for n in skipped)}. "
        "Pass subnet to scan one of them." if skipped else ""
    )
    if not found:
        return f"Scanned {scanned}: no TriCaster answered on port 80." + note
    rows = []
    for info in found:
        name, host, port = registry.resolve(info["host"])
        if name is None:
            name = registry.add(_unit_label(info), host, port)
            registry.set_identity(name, _identity(info))
        rows.append(
            f"{'*' if name == registry.active else ' '} {name:<22} {host:<15} "
            f"{info.get('product_name', '?')} {info.get('product_version', '?')}  "
            f"session: {info.get('session_name', '?')}"
        )
    registry.save()
    return (
        f"Scanned {scanned}: {len(found)} TriCaster(s) found (* = selected)\n" + "\n".join(rows)
        + note + "\n\nUse use_tricaster with a name to select one."
    )


def _use_tricaster(ref: str | None) -> str:
    if not ref:
        return registry.describe()
    name, host, port = registry.resolve(ref)
    if not units.is_private_host(host):
        raise ValueError(
            f"Refusing {units._fmt(host, port)}: only private/LAN addresses can be used as a TriCaster. "
            "Selection unchanged."
        )
    info = _probe(host, port, timeout=TIMEOUT)
    if info is None:
        raise ValueError(f"No TriCaster answered at {units._fmt(host, port)}. Selection unchanged.")
    if name is None:
        name = registry.add(_unit_label(info), host, port)
    registry.set_identity(name, _identity(info))  # an explicit selection re-baselines identity
    registry.select(name)
    return (
        f"Selected '{name}' at {units._fmt(host, port)}: {info.get('product_name', '?')} "
        f"{info.get('product_version', '?')}, session '{info.get('session_name', '?')}'.\n\n"
        + registry.describe()
    )


# ---------------------------------------------------------------------------
# Capability discovery (cached) and shortcut validation
# ---------------------------------------------------------------------------

_caps_cache: dict[tuple[str, int], dict] = {}  # (host, port) -> {"t": monotonic, "ok": bool, "data": caps}


def capabilities(refresh: bool = False) -> dict:
    """
    What the selected TriCaster is and has.

    Cached per unit for CAPS_TTL_SECONDS. A failed discovery is remembered for
    FAIL_TTL_SECONDS (so an unreachable unit costs one short timeout, not one per command),
    and an earlier good discovery keeps being served for up to STALE_MAX_SECONDS while
    refreshes fail. refresh=True always re-queries and never overwrites a good cache with
    a failure.

    Keys: host, unit, product ({tag: text}), switcher (see discovery.parse_switcher),
    shortcuts ({name: Shortcut}), errors ([str]).
    Raises units.NoUnitError if no TriCaster is selected, and ValueError if the address
    now answers as a different unit than the one that was selected.
    """
    key = registry.target()
    hit = _caps_cache.get(key)
    now = time.monotonic()
    if not refresh and hit:
        ttl = CAPS_TTL_SECONDS if hit.get("ok", True) else FAIL_TTL_SECONDS
        if now - hit["t"] < ttl:
            return hit["data"]

    caps: dict = {"host": units._fmt(*key), "unit": registry.active, "errors": []}
    steps = (
        ("product", lambda: discovery.parse_version(_get("/v1/version", STEP_TIMEOUTS["product"]))),
        ("switcher", lambda: discovery.parse_switcher(_get("/v1/dictionary?key=switcher", STEP_TIMEOUTS["switcher"]))),
        (
            "shortcuts",
            lambda: discovery.parse_shortcuts_config(
                _get("/v1/dictionary?key=shortcuts_config", STEP_TIMEOUTS["shortcuts"])
            ),
        ),
    )
    for step, fn in steps:
        try:
            caps[step] = fn()
        except Exception as e:  # network or XML problems must not break control tools
            caps["errors"].append(f"{step}: {e}")
    if "product" in caps:  # refuse (not swallow) a unit that is no longer who it was
        p = caps["product"]
        registry.check_identity(registry.active, p.get("machine_name") or p.get("product_id"))

    if not caps["errors"]:
        _caps_cache[key] = {"t": now, "ok": True, "data": caps}
        return caps
    if refresh:
        return caps
    if hit and hit.get("ok", True) and now - hit["t"] < STALE_MAX_SECONDS:
        hit["t"] = now - CAPS_TTL_SECONDS + FAIL_TTL_SECONDS  # keep serving it; retry after FAIL_TTL
        return hit["data"]
    _caps_cache[key] = {"t": now, "ok": False, "data": caps}
    return caps


def _check_shortcut(name: str, caps: dict | None = None) -> str | None:
    """Return an error message if `name` is not a shortcut on this unit, else None.
    This is a typo guard. If discovery is unavailable we do not block: the TriCaster is the authority."""
    caps = capabilities() if caps is None else caps
    known = caps.get("shortcuts")
    if known is None or name in known:
        return None
    product = caps.get("product", {})
    hints = discovery.suggest(name, known)
    msg = (
        f"'{name}' is not a shortcut on this TriCaster "
        f"({product.get('product_name', 'unknown model')} {product.get('product_version', '')}). "
    )
    if hints:
        msg += (
            f"Similar names: {', '.join(hints)}. These are NOT guaranteed to do the same thing: "
            "check with list_shortcuts before using one. "
        )
    return msg + "Nothing was sent."


def _send(name: str, value: str | None = None, **kwargs) -> str:
    """Validate a shortcut against the unit's own shortcut list, then send it."""
    caps = capabilities()  # one discovery lookup per command
    err = _check_shortcut(name, caps)
    if err:
        raise ValueError(err)
    declared = (caps.get("shortcuts") or {}).get(name)
    if declared and declared.arguments and kwargs:
        bad = [k for k in kwargs if k not in declared.arguments]
        if bad:
            raise ValueError(
                f"'{name}' does not take {', '.join(bad)}. "
                f"Its arguments are: {', '.join(declared.arguments)}. Nothing was sent."
            )
    return shortcut(name, value, **kwargs)


def _present(**fields) -> dict:
    """Drop arguments the caller did not supply."""
    return {k: v for k, v in fields.items() if v is not None}


def _exactly_one(label: str, **fields) -> None:
    """Flowics addresses scenes/overlays/providers by name OR id; require one of the two."""
    given = [k for k, v in fields.items() if v is not None]
    if len(given) != 1:
        raise ValueError(f"Provide exactly one of {' or '.join(fields)} for the {label}.")


def _check_index(kind: str, n: int, available: list[str] | None) -> None:
    """Reject e.g. ddr3 on a unit with two DDRs. `available` are names like ['DDR1','DDR2']."""
    if available and f"{kind.upper()}{n}" not in available:
        raise ValueError(
            f"This TriCaster has {', '.join(available)}; {kind.upper()}{n} does not exist. "
            f"Nothing was sent."
        )


ME_PROP = {
    "type": "integer",
    "minimum": 1,
    "description": (
        "M/E number (1 = M/E 1, which is V1). Omit to control the main switcher. "
        "See get_capabilities for how many M/Es this unit has."
    ),
}


def _me_prefix(me) -> str:
    """Shortcut prefix for the main switcher (me=None) or M/E `me` (1-based). Rejects anything else."""
    if me is None:
        return "main"
    if isinstance(me, bool) or not isinstance(me, int):
        raise ValueError(f"'me' must be a whole number such as 2, not {me!r}. Nothing was sent.")
    count = len((capabilities().get("switcher") or {}).get("virtual_inputs") or [])
    if not count:
        raise ValueError("This TriCaster did not report any M/Es. Nothing was sent.")
    if not 1 <= me <= count:
        raise ValueError(f"This TriCaster has {count} M/E(s); M/E {me} does not exist. Nothing was sent.")
    return f"v{me}"


def _me_label(me) -> str:
    return "Main" if me is None else f"M/E {me}"


def _dsk_slots(root: ET.Element) -> list[ET.Element]:
    """The main switcher's DSK layers. The switcher lists one trailing empty placeholder
    overlay that is not a DSK (a Mini S reports 3 slots for its 2 DSKs)."""
    overlays = root.find("switcher_overlays")
    slots = list(overlays) if overlays is not None else []
    return slots[:-1] if slots and not slots[-1].get("source") else slots


def _check_dsk(dsk: int) -> None:
    n = (capabilities().get("switcher") or {}).get("dsk_layers")
    if n is not None and not 1 <= dsk <= n:
        raise ValueError(f"This TriCaster has {n} DSK layer(s); DSK{dsk} does not exist. Nothing was sent.")


def _dsk_is_on(dsk: int) -> bool:
    """On-air state of main-switcher DSK `dsk` (1-based) from the switcher dictionary."""
    slots = _dsk_slots(ET.fromstring(dictionary("switcher")))
    if not 1 <= dsk <= len(slots):
        raise ValueError(f"DSK{dsk} does not exist: this switcher has {len(slots)} DSK layer(s).")
    tbar = slots[dsk - 1].find("tbar")
    pos = float(tbar.get("position", "0")) if tbar is not None else 0.0
    if pos <= 0.01:
        return False
    if pos >= 0.99:
        return True
    raise ValueError(f"DSK{dsk} is mid-transition (T-bar at {pos:.0%}); try again in a moment.")


def _dsk_readback(dsk: int, want_on: bool) -> str:
    """After a take (a toggle), confirm the layer really changed, so a retry is an informed one."""
    # State lags the command by about a second on real units (seen on a Mini S), so poll briefly.
    deadline = time.monotonic() + READBACK_TIMEOUT
    while True:
        time.sleep(READBACK_DELAY)
        try:
            now_on = _dsk_is_on(dsk)
        except ValueError as e:
            return f"Read-back: {e}"
        if now_on == want_on or time.monotonic() >= deadline:
            break
    if now_on == want_on:
        return f"Confirmed: DSK{dsk} is now {'on' if now_on else 'off'} air."
    return (
        f"WARNING: DSK{dsk} still reads {'on' if now_on else 'off'} air after the take. Check the output "
        "before sending anything else; do not repeat the command blindly, it is a toggle."
    )


def _all_states() -> dict[str, str]:
    """Every shortcut_states entry as {name: value}; empty if the unit's answer cannot be parsed."""
    try:
        root = ET.fromstring(dictionary("shortcut_states"))
    except ET.ParseError:
        return {}
    return {el.get("name"): el.get("value", "") for el in root if el.get("name")}


def _state_value(name: str) -> str | None:
    """One shortcut_states lookup; None if the unit does not report that name."""
    return _all_states().get(name)


def _row_readback(prefix: str, row: str, wanted: str) -> str:
    """After setting a row's source, confirm what the unit reports. Rows can be linked (colour groups),
    and the unit accepts any source name, so a mismatch is reported rather than hidden."""
    state_name = f"{prefix}_{row}_row_named_input"
    deadline = time.monotonic() + READBACK_TIMEOUT
    while True:
        time.sleep(READBACK_DELAY)
        value = _state_value(state_name)
        if (value is not None and value.casefold() == wanted.casefold()) or time.monotonic() >= deadline:
            break
    if value is None:
        return f"Read-back: {state_name} could not be read back from this unit."
    if value.casefold() == wanted.casefold():
        return f"Confirmed: {row.upper()} row is now {value}."
    return (
        f"WARNING: the unit reports {row.upper()} row as '{value}', not '{wanted}'. A linked row or a "
        "misspelled source name may be the cause. Check before relying on it."
    )


def _feeds_main_program(me: int) -> bool | None:
    """True/False if M/E `me` is/is not on Main program per the tally; None if the tally cannot be read."""
    try:
        root = ET.fromstring(dictionary("tally"))
    except (ET.ParseError, OSError, ValueError):
        return None
    return any((c.get("name") or "").casefold() == f"v{me}" and c.get("on_pgm") == "true" for c in root)


def _live_note(me) -> str:
    if me is None:
        return ""
    feeds = _feeds_main_program(me)
    if feeds is None:
        return f" Note: could not read the tally, so it is unknown whether M/E {me} is on Main program."
    return f" Note: M/E {me} is on Main program, so this change is live." if feeds else ""


def _me_effect(me: int) -> str:
    """Background effect path of M/E `me` (the `effect` attribute of its V input), or ''."""
    root = ET.fromstring(dictionary("switcher"))
    for el in root.iter("simulated_input"):
        if el.get("simulated_input_number") == f"V{me}":
            return el.get("effect", "") or ""
    return ""


def _is_effect_mode(me: int) -> bool:
    """An M/E whose background is a LiveSet is in Effect mode: it has no A->B transition."""
    return _me_effect(me).strip().lower().endswith(".liveset")


def _refuse_in_effect_mode(me, what: str) -> None:
    if me is not None and _is_effect_mode(me):
        raise ValueError(
            f"M/E {me} is in Effect mode (a LiveSet is loaded), which has no A to B transition, so {what} "
            "is not available. Nothing was sent."
        )


def _main_only(args: dict, tool: str) -> None:
    if args.get("me") is not None:
        raise ValueError(f"{tool} is Main-only; M/Es have no fade to black. Nothing was sent.")


def _airr_loaded(me: int) -> bool:
    """True if M/E `me` has a Vizion AI/R effect as its background (its path contains 'VizAR')."""
    return "vizar" in _me_effect(me).lower()


def _me_state(me: int) -> str:
    """Readable state of one M/E: rows, effect and mode, AI/R, KEYs."""
    prefix = _me_prefix(me)
    states = _all_states()
    effect = _me_effect(me)
    lines = [f"=== {_me_label(me)} State ==="]
    for row, label in (("a", "Program (A)"), ("b", "Preview (B)")):
        lines.append(f"{label}: {states.get(f'{prefix}_{row}_row_named_input') or '(not reported)'}")
    for row in ("c", "d"):
        value = states.get(f"{prefix}_{row}_row_named_input")
        if value:
            lines.append(f"{row.upper()} row: {value}")
    lines.append(f"Effect: {effect or '(none)'}")
    lines.append(f"Mode: {'effect' if _is_effect_mode(me) else 'mix'}")
    airr = _airr_loaded(me)
    lines.append(f"AI/R effect loaded: {'yes' if airr else 'no'}")
    if airr:
        cal = states.get(f"{prefix}_c_ai_calibration_state")
        lines.append("Calibration: " + {"true": "calibrating", "false": "not calibrating"}.get(cal, "(not reported)"))
    for key in range(1, 5):
        raw = states.get(f"{prefix}_dsk{key}_value")
        if raw is not None:
            try:
                lines.append(f"KEY{key}: {'on' if float(raw) >= 0.5 else 'off'}")
            except ValueError:
                lines.append(f"KEY{key}: (unreadable {raw!r})")
    note = _live_note(me).strip()
    if note:
        lines.append(note)
    return chr(10).join(lines)


def _await_fade(prefix: str, want: str) -> str | None:
    """Poll `{prefix}_background_select_fade` until it reads `want` ('true'/'false') or time runs out.
    Returns the last value read (None if the unit does not report it)."""
    deadline = time.monotonic() + READBACK_TIMEOUT
    while True:
        time.sleep(READBACK_DELAY)
        value = _state_value(f"{prefix}_background_select_fade")
        if value == want or time.monotonic() >= deadline:
            return value


def _key_is_on(prefix: str, key: int) -> bool:
    """On-air state of KEY `key` on an M/E, from its `{prefix}_dsk{key}_value` state."""
    raw = _state_value(f"{prefix}_dsk{key}_value")
    if raw is None:
        raise ValueError(
            f"This unit does not report the state of {prefix} KEY{key}, so a take (a toggle) will not be "
            "sent blind. Nothing was sent."
        )
    try:
        pos = float(raw)
    except ValueError:
        raise ValueError(f"{prefix} KEY{key} reports an unreadable state {raw!r}. Nothing was sent.")
    if pos <= 0.01:
        return False
    if pos >= 0.99:
        return True
    raise ValueError(f"KEY{key} is mid-transition (at {pos:.0%}); try again in a moment. Nothing was sent.")


def _key_readback(prefix: str, key: int, want_on: bool) -> str:
    """After a take (a toggle), confirm the KEY really changed, so a retry is an informed one."""
    deadline = time.monotonic() + READBACK_TIMEOUT
    while True:
        time.sleep(READBACK_DELAY)
        try:
            now_on = _key_is_on(prefix, key)
        except ValueError as e:
            if time.monotonic() >= deadline:
                reason = str(e).replace(" Nothing was sent.", "")
                return (
                    f"Read-back: could not confirm KEY{key} afterwards ({reason}). The take WAS sent and it is "
                    "a toggle: check the output before sending anything else."
                )
            continue
        if now_on == want_on or time.monotonic() >= deadline:
            break
    if now_on == want_on:
        return f"Confirmed: KEY{key} is now {'on' if now_on else 'off'} air."
    return (
        f"WARNING: KEY{key} still reads {'on' if now_on else 'off'} air after the take. Check the output "
        "before sending anything else; do not repeat the command blindly, it is a toggle."
    )


def _file_effects(switcher: str = "main") -> list[str]:
    """File-based effects in a switcher's effect bin ('main' or 'v1'..), in order (excludes cut and fade)."""
    root = ET.fromstring(dictionary("switcher_ui_effects"))
    main = next((sw for sw in root.iter("switcher") if sw.get("name") == switcher), None)
    bin_ = main.find("effect_bin") if main is not None else None
    if bin_ is None:
        raise ValueError("This TriCaster did not report a transition effects bin.")
    paths = [e.get("effect", "") for e in bin_]
    return [p for p in paths if p and p.lower() not in ("cut", "fade")]


def _effect_label(path: str) -> str:
    return re.split(r"[\\/]", path)[-1].rsplit(".", 1)[0]


def _resolve_effect(query: str, switcher: str = "main") -> tuple[int, str]:
    """Match a name/path against the effect bin -> (1-based index for select_index, label)."""
    paths = _file_effects(switcher)
    labels = [_effect_label(p) for p in paths]
    q = query.strip().lower()
    hits = [i for i, (p, l) in enumerate(zip(paths, labels)) if q in (p.lower(), l.lower(), l.lower() + ".trans")]
    hits = hits or [i for i, l in enumerate(labels) if q and q in l.lower()]
    if len(hits) == 1:
        if paths[hits[0]].lower().endswith(".liveset"):
            raise ValueError(
                f"'{labels[hits[0]]}' is a LiveSet slot. Selecting it would switch this M/E into Effect mode "
                "(loading LiveSets is not supported by this tool). Nothing was sent."
            )
        return hits[0] + 1, labels[hits[0]]
    if not hits:
        raise ValueError(
            f"No transition effect matches '{query}'. Available: cut, fade, {', '.join(labels)}. Nothing was sent."
        )
    raise ValueError(
        f"'{query}' matches several effects: {', '.join(labels[i] for i in hits)}. Be more specific. Nothing was sent."
    )


def _record_shortcut(recorder: int) -> str:
    """Both TriCaster families expose a single record control, not one per recorder."""
    if recorder != 1:
        raise ValueError(
            "This TriCaster has one record control, which starts every enabled recorder row; "
            "individual recorders cannot be started separately. To choose which rows record, use "
            "send_shortcut record_setting with params {setting: 'row_2_ischecked'} and value 'true'. "
            "Nothing was sent."
        )
    return "record_toggle"


def _describe_capabilities(caps: dict) -> str:
    prod = caps.get("product", {})
    sw = caps.get("switcher", {})
    sc = caps.get("shortcuts", {})
    lines = [
        f"=== {prod.get('product_name', 'TriCaster')} ({prod.get('product_model', '?')}) ===",
        f"Unit: {caps.get('unit') or '-'}   Host: {caps['host']}   Software: {prod.get('product_version', '?')} "
        f"(build {prod.get('product_build_no', '?')})",
        f"Session: {prod.get('session_name', '?')}  "
        f"{prod.get('session_x_resolution', '?')}x{prod.get('session_y_resolution', '?')} "
        f"@ {prod.get('session_frame_rate', '?')}  outputs: {prod.get('output_count', '?')}",
    ]
    if sw:
        lines += [
            f"Inputs ({len(sw['inputs'])}): {', '.join(sw['inputs']) or '-'}",
            f"Buffers ({len(sw['buffers'])}): {', '.join(sw['buffers']) or '-'}",
            f"DDRs: {', '.join(sw['ddrs']) or '-'}   GFX: {', '.join(sw['gfx']) or '-'}",
            f"Virtual inputs: {', '.join(sw['virtual_inputs']) or '-'}",
            f"DSK layers on main switcher: {sw['dsk_layers']}",
        ]
    if sc:
        documented = sum(1 for v in sc.values() if not v.undocumented and not v.internal_only)
        lines.append(
            f"Shortcuts defined by this software: {len(sc)} "
            f"({documented} documented, {len(sc) - documented} undocumented/internal). "
            "Note: this is the software's catalog, not a list of installed hardware."
        )
    if caps["errors"]:
        lines.append("Discovery problems: " + "; ".join(caps["errors"]))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# MCP Server setup
# ---------------------------------------------------------------------------

server = Server("tricaster-mcp")


@server.list_tools()
async def list_tools() -> list[Tool]:
    return [
        # ── System info ────────────────────────────────────────────────────
        Tool(
            name="get_system_info",
            description="Get TriCaster model, version, session name, and resolution.",
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
        Tool(
            name="find_tricasters",
            description=(
                "Scan the local network for TriCasters and list what answers: name, address, model, "
                "software version and session. Probes port 80 (/v1/version) on each address of this "
                "computer's /24 networks, or of `subnet`. Found units are remembered; select one with "
                "use_tricaster."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "subnet": {"type": "string", "description": "CIDR to scan, e.g. '10.10.13.0/24' (max /22). Default: this computer's own /24 networks."}
                },
                "required": [],
            },
        ),
        Tool(
            name="use_tricaster",
            description=(
                "Choose which TriCaster all other tools control, by remembered name or address "
                "(e.g. 'tc2' or '10.10.13.128'). With no argument, lists the known units and which "
                "is selected. The choice is remembered across restarts."
            ),
            inputSchema={
                "type": "object",
                "properties": {"unit": {"type": "string", "description": "Unit name or host[:port]"}},
                "required": [],
            },
        ),
        Tool(
            name="list_transition_effects",
            description="List the transition effects in this unit's effect bin that set_transition_effect can select.",
            inputSchema={"type": "object", "properties": {"me": ME_PROP}, "required": []},
        ),
        Tool(
            name="get_capabilities",
            description=(
                "Identify this TriCaster and what it has: model, software version, session, "
                "input/DDR/GFX/DSK counts, and how many shortcuts its software defines. "
                "Cached for 5 minutes; pass refresh=true after a session or software change."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "refresh": {"type": "boolean", "description": "Re-query the unit instead of using the cache"}
                },
                "required": [],
            },
        ),
        Tool(
            name="list_shortcuts",
            description=(
                "Search the shortcuts this TriCaster's software defines (read live from the unit, "
                "so it reflects its software version). Returns name, value type and description."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "contains": {"type": "string", "description": "Substring to match in the shortcut name, e.g. 'main_dsk1' or 'macro'"},
                    "include_undocumented": {"type": "boolean", "description": "Also list undocumented/internal shortcuts (default false)"},
                    "limit": {"type": "integer", "description": "Max results (default 50)"},
                },
                "required": [],
            },
        ),
        Tool(
            name="get_tally",
            description=(
                "Get tally state for all inputs — which sources are on Program "
                "and which are on Preview."
            ),
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
        Tool(
            name="list_sources",
            description=(
                "List all available input sources by name (inputs, DDRs, buffers, graphics, etc.). "
                "Use this to discover valid source names before calling switch_program or switch_preview."
            ),
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),

        # ── Switcher ───────────────────────────────────────────────────────
        Tool(
            name="get_switcher_state",
            description=(
                "Get the current switcher state: Program source, Preview source, "
                "active effect/transition, and T-bar position. With `me`, shows that M/E instead: "
                "A/B (and C/D) rows, effect and mode (mix or effect), AI/R status, and KEYs."
            ),
            inputSchema={"type": "object", "properties": {"me": ME_PROP}, "required": []},
        ),
        Tool(
            name="switch_program",
            description=(
                "Cut directly to a new Program source (no transition). With `me`, sets the A (program) row of that M/E instead of Main. "
                "Use list_sources to see valid source names. "
                "Common sources: input1–inputN, ddr1, ddr2, gfx1, gfx2, bfr1–bfrN, black."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "source": {
                        "type": "string",
                        "description": "Source name, e.g. 'input1', 'ddr1', 'gfx1', 'black'",
                    },
                    "me": ME_PROP,
                },
                "required": ["source"],
            },
        ),
        Tool(
            name="switch_preview",
            description=(
                "Set the Preview row to a new source without going to air. With `me`, sets the B (preview) row of that M/E instead of Main. "
                "Use list_sources to see valid source names."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "source": {
                        "type": "string",
                        "description": "Source name, e.g. 'input2', 'ddr1', 'gfx2'",
                    },
                    "me": ME_PROP,
                },
                "required": ["source"],
            },
        ),
        Tool(
            name="set_me_row",
            description=(
                "Set the source on one row of an M/E: A (program), B (preview), C or D. C is the tracking "
                "camera row for Vizion AI/R. Use switch_program / switch_preview with `me` for A/B. Rows "
                "may be linked, so the result is read back and a mismatch is reported."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "me": ME_PROP,
                    "row": {"type": "string", "enum": ["a", "b", "c", "d"], "description": "Which row"},
                    "source": {"type": "string", "description": "Source name, e.g. 'input1', 'ddr1'"},
                },
                "required": ["me", "row", "source"],
            },
        ),
        Tool(
            name="ai_calibration",
            description=(
                "Vizion AI/R camera training on an M/E that has the AI/R effect loaded: start, stop or reset "
                "the calibration of the C-row camera. Train before enabling Talent in Front or placing inserts. "
                "Reset discards the training and needs confirm=true; start/reset on an M/E that is on Main "
                "program also need confirm=true. Talent in Front, Remove Background and insert opacity are "
                "not controllable through the TriCaster API; use the TriCaster's own UI."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "me": ME_PROP,
                    "action": {"type": "string", "enum": ["start", "stop", "reset"]},
                    "confirm": {"type": "boolean", "description": "Required for reset, and for start/reset on air"},
                },
                "required": ["me", "action"],
            },
        ),
        Tool(
            name="auto_transition",
            description=(
                "Perform an Auto transition on the main switcher background layer "
                "(takes Preview to Program using the current effect)."
            ),
            inputSchema={"type": "object", "properties": {"me": ME_PROP}, "required": []},
        ),
        Tool(
            name="cut_transition",
            description="Perform an instant Cut transition (Program ↔ Preview).",
            inputSchema={"type": "object", "properties": {"me": ME_PROP}, "required": []},
        ),
        Tool(
            name="set_transition_effect",
            description=(
                "Set the active transition effect on the main background switcher (or on an M/E with `me`; not available while that M/E is in Effect mode): 'cut', "
                "'fade'/'dissolve', or the name of a file-based effect in this unit's effect bin "
                "(e.g. 'Flash', 'Clouds'). Use list_transition_effects to see what is available."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "effect": {
                        "type": "string",
                        "description": "'cut', 'fade'/'dissolve', or an effect name from list_transition_effects",
                    },
                    "me": ME_PROP,
                },
                "required": ["effect"],
            },
        ),

        # ── DSK (downstream keyers) ────────────────────────────────────────
        Tool(
            name="dsk_on",
            description="Bring a DSK (downstream keyer) layer on air. With `me`, brings KEY n of that M/E on air instead.",
            inputSchema={
                "type": "object",
                "properties": {
                    "dsk": {
                        "type": "integer",
                        "description": "DSK number (1-based; see get_capabilities for how many this unit has)",
                        "minimum": 1,
                    },
                    "me": ME_PROP,
                },
                "required": ["dsk"],
            },
        ),
        Tool(
            name="dsk_off",
            description="Take a DSK (downstream keyer) layer off air. With `me`, takes KEY n of that M/E off air instead.",
            inputSchema={
                "type": "object",
                "properties": {
                    "dsk": {
                        "type": "integer",
                        "description": "DSK number (1-based; see get_capabilities for how many this unit has)",
                        "minimum": 1,
                    },
                    "me": ME_PROP,
                },
                "required": ["dsk"],
            },
        ),
        Tool(
            name="dsk_auto",
            description="Auto-transition a DSK layer on or off. With `me`, auto-transitions KEY n of that M/E instead.",
            inputSchema={
                "type": "object",
                "properties": {
                    "dsk": {"type": "integer", "description": "DSK number (1-based; see get_capabilities for how many this unit has)", "minimum": 1},
                    "me": ME_PROP,
                },
                "required": ["dsk"],
            },
        ),

        # ── Recording ─────────────────────────────────────────────────────
        Tool(
            name="start_record",
            description="Start recording (starts every enabled recorder row; only recorder 1 is addressable).",
            inputSchema={
                "type": "object",
                "properties": {
                    "recorder": {
                        "type": "integer",
                        "description": "Recorder number (default 1)",
                        "default": 1,
                    }
                },
                "required": [],
            },
        ),
        Tool(
            name="stop_record",
            description="Stop recording. Optionally specify recorder number (default: 1).",
            inputSchema={
                "type": "object",
                "properties": {
                    "recorder": {
                        "type": "integer",
                        "description": "Recorder number (default 1)",
                        "default": 1,
                    }
                },
                "required": [],
            },
        ),
        Tool(
            name="get_record_state",
            description="Get the current recording state (active/inactive). Optionally specify recorder number (default: 1).",
            inputSchema={
                "type": "object",
                "properties": {
                    "recorder": {
                        "type": "integer",
                        "description": "Recorder number (default 1)",
                        "default": 1,
                    }
                },
                "required": [],
            },
        ),

        # ── Streaming ─────────────────────────────────────────────────────
        Tool(
            name="start_stream",
            description="Start streaming on the primary streamer.",
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
        Tool(
            name="stop_stream",
            description="Stop streaming on the primary streamer.",
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
        Tool(
            name="get_stream_state",
            description="Get the current streaming state (active/inactive).",
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),

        # ── Fade to Black ─────────────────────────────────────────────────
        Tool(
            name="fade_to_black",
            description=(
                "Fade the program output to black using an auto transition. "
                "Call again to fade back up from black."
            ),
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
        Tool(
            name="take_to_black",
            description="Instantly cut the program output to black (no transition).",
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),

        # ── Audio mixer ───────────────────────────────────────────────────
        Tool(
            name="get_audio_state",
            description=(
                "Get the current state of all audio channels: mute status and volume levels. "
                "Returns a summary of the audio mixer."
            ),
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
        Tool(
            name="set_audio_mute",
            description=(
                "Mute or unmute an audio channel. "
                "Channel names: 'master', 'input1'–'input8', 'ddr1', 'ddr2', 'aux1', 'phones'."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "channel": {
                        "type": "string",
                        "description": "Channel name, e.g. 'master', 'input1', 'ddr1'",
                    },
                    "mute": {
                        "type": "boolean",
                        "description": "True to mute, False to unmute",
                    },
                },
                "required": ["channel", "mute"],
            },
        ),
        Tool(
            name="set_audio_volume",
            description=(
                "Set the volume (gain) of an audio channel. "
                "Value is a float; 0 = unity gain, negative = lower, positive = louder. "
                "Channel names: 'master', 'input1'–'input8', 'ddr1', 'ddr2', 'aux1', 'phones'."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "channel": {
                        "type": "string",
                        "description": "Channel name, e.g. 'master', 'input1', 'ddr1'",
                    },
                    "volume": {
                        "type": "number",
                        "description": "Volume level as a float (0 = unity)",
                    },
                },
                "required": ["channel", "volume"],
            },
        ),

        # ── DDR (media players) ───────────────────────────────────────────
        Tool(
            name="get_ddr_status",
            description=(
                "Get the current status of a DDR (media player): playback state, "
                "timecode position, clip name, loop, and autoplay mode."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "ddr": {"type": "integer", "description": "DDR number (1-based; see get_capabilities for how many this unit has)", "minimum": 1}
                },
                "required": ["ddr"],
            },
        ),
        Tool(
            name="ddr_play",
            description="Play a DDR (media player).",
            inputSchema={
                "type": "object",
                "properties": {
                    "ddr": {"type": "integer", "description": "DDR number (1-based; see get_capabilities for how many this unit has)", "minimum": 1}
                },
                "required": ["ddr"],
            },
        ),
        Tool(
            name="ddr_stop",
            description="Stop/pause a DDR (media player).",
            inputSchema={
                "type": "object",
                "properties": {
                    "ddr": {"type": "integer", "description": "DDR number (1-based; see get_capabilities for how many this unit has)", "minimum": 1}
                },
                "required": ["ddr"],
            },
        ),
        Tool(
            name="ddr_set_loop",
            description="Enable or disable loop mode on a DDR (media player).",
            inputSchema={
                "type": "object",
                "properties": {
                    "ddr": {"type": "integer", "description": "DDR number (1-based; see get_capabilities for how many this unit has)", "minimum": 1},
                    "enabled": {"type": "boolean", "description": "True to enable loop, False to disable"},
                },
                "required": ["ddr", "enabled"],
            },
        ),
        Tool(
            name="ddr_set_autoplay",
            description="Enable or disable autoplay mode on a DDR (media player).",
            inputSchema={
                "type": "object",
                "properties": {
                    "ddr": {"type": "integer", "description": "DDR number (1-based; see get_capabilities for how many this unit has)", "minimum": 1},
                    "enabled": {"type": "boolean", "description": "True to enable autoplay, False to disable"},
                },
                "required": ["ddr", "enabled"],
            },
        ),

        # ── Media browser ─────────────────────────────────────────────────
        Tool(
            name="browse_media",
            description=(
                "Browse available media files on the TriCaster. "
                "Optionally provide a path to browse a specific folder."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Optional folder path to browse (leave empty for root)",
                    }
                },
                "required": [],
            },
        ),

        # ── Macros ────────────────────────────────────────────────────────
        Tool(
            name="list_macros",
            description="List all available macros (system and session) by name and ID.",
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
        Tool(
            name="run_macro",
            description="Execute a macro by name.",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Macro name as shown in the macro list"}
                },
                "required": ["name"],
            },
        ),

        # ── Flowics graphics buffers (software 8-6) ───────────────────────
        Tool(
            name="flowics_set_scene",
            description=(
                "Put a Flowics scene on air on a Flowics graphics buffer. Give the scene by "
                "name or by id. Only on software that has Flowics support (8-6)."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "index": {"type": "integer", "description": "Flowics graphics buffer index"},
                    "scene": {"type": "string", "description": "Scene name"},
                    "scene_id": {"type": "string", "description": "Scene id (use instead of name)"},
                },
                "required": ["index"],
            },
        ),
        Tool(
            name="flowics_set_text",
            description="Set the value of a Flowics text control on an overlay (overlay by name or id).",
            inputSchema={
                "type": "object",
                "properties": {
                    "index": {"type": "integer", "description": "Flowics graphics buffer index"},
                    "overlay": {"type": "string", "description": "Overlay name"},
                    "overlay_id": {"type": "string", "description": "Overlay id (use instead of name)"},
                    "control": {"type": "string", "description": "Text control name"},
                    "value": {"type": "string", "description": "Text to set"},
                },
                "required": ["index", "control", "value"],
            },
        ),
        Tool(
            name="flowics_overlay",
            description=(
                "Transition a Flowics overlay's visibility (overlay by name or id). "
                "`transition` is passed through to the TriCaster as-is."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "index": {"type": "integer", "description": "Flowics graphics buffer index"},
                    "overlay": {"type": "string", "description": "Overlay name"},
                    "overlay_id": {"type": "string", "description": "Overlay id (use instead of name)"},
                    "transition": {"type": "string", "description": "Transition to perform, e.g. 'in' or 'out'"},
                },
                "required": ["index", "transition"],
            },
        ),
        Tool(
            name="flowics_take_all_out",
            description="Transition every Flowics overlay out on a Flowics graphics buffer.",
            inputSchema={
                "type": "object",
                "properties": {"index": {"type": "integer", "description": "Flowics graphics buffer index"}},
                "required": ["index"],
            },
        ),

        # ── Layer Z position / apply-to-comp (software 8-6) ───────────────
        Tool(
            name="set_layer_z",
            description=(
                "Set (or nudge) a layer's position on the Z axis. `target` is a layer prefix such as "
                "'main_dsk1', 'v1_dsk2', 'main_a', 'previz_b'. Use list_shortcuts with "
                "contains='position_z' to see the valid targets on this unit."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "Layer prefix, e.g. 'main_dsk1'"},
                    "value": {"type": "number", "description": "Z position, or the amount to move by if relative"},
                    "relative": {"type": "boolean", "description": "Translate by value instead of setting it (default false)"},
                },
                "required": ["target", "value"],
            },
        ),
        Tool(
            name="apply_layer_to_comp",
            description=(
                "Turn on/off applying one aspect of a layer to the composition: crop, position, "
                "rotation, tbar or zoom. `target` is a layer prefix such as 'main_dsk1' or 'v1_dsk2'."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "Layer prefix, e.g. 'main_dsk1'"},
                    "aspect": {"type": "string", "enum": ["crop", "position", "rotation", "tbar", "zoom"]},
                    "enabled": {"type": "boolean", "description": "Default true"},
                },
                "required": ["target", "aspect"],
            },
        ),

        # ── Raw / advanced ────────────────────────────────────────────────
        Tool(
            name="send_shortcut",
            description=(
                "Send any raw shortcut command to the TriCaster. "
                "Use this for advanced/custom control not covered by other tools. "
                "The name is checked against this unit's own shortcut list first (see list_shortcuts)."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Shortcut name, e.g. 'main_background_auto'"},
                    "value": {"type": "string", "description": "Optional value for the shortcut"},
                    "params": {
                        "type": "object",
                        "description": (
                            "Extra named arguments for shortcuts that take several (see list_shortcuts "
                            "'args'), e.g. {\"index\": 1, \"overlay\": \"Lower third\"}. Use `value` for the "
                            "shortcut's value."
                        ),
                    },
                    "force": {"type": "boolean", "description": "Send even if the name is not in this unit's shortcut list (default false)"},
                },
                "required": ["name"],
            },
        ),
        Tool(
            name="get_dictionary",
            description=(
                "Read any TriCaster state dictionary by key. "
                "Common keys: switcher, tally, buffer, macros_list, switcher_ui_effects, filebrowser, audiomixer, ddr_timecode."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "key": {"type": "string", "description": "Dictionary key, e.g. 'switcher', 'tally'"}
                },
                "required": ["key"],
            },
        ),
        Tool(
            name="get_datalink",
            description="Get all current DataLink key/value pairs (live data fields like scores, time, etc.).",
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
        Tool(
            name="set_datalink",
            description="Set a DataLink key to a value (e.g. update a score or text field).",
            inputSchema={
                "type": "object",
                "properties": {
                    "key": {"type": "string", "description": "DataLink key name"},
                    "value": {"type": "string", "description": "Value to set"},
                },
                "required": ["key", "value"],
            },
        ),
    ]


# ---------------------------------------------------------------------------
# Tool handlers
# ---------------------------------------------------------------------------

def _unit_footer(tool: str) -> str | None:
    """Every reply says which TriCaster it went to, so a wrong selection is visible."""
    if tool in ("find_tricasters", "use_tricaster"):
        return None
    try:
        return f"[TriCaster: {registry.active} @ {units._fmt(*registry.target())}]"
    except ValueError:
        return None


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    try:
        result = _handle(name, arguments)
    except ValueError as e:  # validation failures: nothing was sent
        result = str(e)
    except Exception as e:
        result = (
            f"Error communicating with TriCaster: {e}. If this was a command, it may or may not have "
            "been executed: check the state (for example get_tally) before retrying, because many "
            "controls are toggles."
        )
    out = [TextContent(type="text", text=result)]
    footer = _unit_footer(name)
    if footer:
        out.append(TextContent(type="text", text=footer))
    return out


def _handle(name: str, args: dict) -> str:
    # ── System info ─────────────────────────────────────────────────────
    if name == "find_tricasters":
        return _find_tricasters(args.get("subnet"))

    if name == "use_tricaster":
        return _use_tricaster(args.get("unit"))

    if name == "list_transition_effects":
        paths = _file_effects(_me_prefix(args.get("me")))
        names = [_effect_label(p) + (" (LiveSet: not selectable here)" if p.lower().endswith(".liveset") else "") for p in paths]
        return "Transition effects: cut, fade" + "".join(f"\n  {i}. {n}" for i, n in enumerate(names, 1))

    if name == "get_system_info":
        return _get("/v1/version")

    if name == "get_capabilities":
        return _describe_capabilities(capabilities(refresh=bool(args.get("refresh"))))

    if name == "list_shortcuts":
        known = capabilities().get("shortcuts")
        if known is None:
            return "Could not read shortcuts_config from the TriCaster: " + "; ".join(capabilities()["errors"])
        needle = args.get("contains", "").lower()
        show_all = bool(args.get("include_undocumented"))
        limit = int(args.get("limit", 50))
        hits = [
            v for k, v in sorted(known.items())
            if needle in k.lower() and (show_all or not (v.undocumented or v.internal_only))
        ]
        rows = []
        for v in hits[:limit]:
            extra = f" args={v.arguments}" if v.arguments else ""
            flag = " [undocumented]" if v.undocumented else ""
            rows.append(f"{v.name}  (value={v.shortcut_type or '-'}, state={v.state_type or '-'}){flag}{extra}  {v.description}".rstrip())
        more = f"\n... {len(hits) - limit} more; narrow with 'contains'." if len(hits) > limit else ""
        return f"{len(hits)} matching shortcut(s)\n" + "\n".join(rows) + more

    if name == "get_tally":
        xml = dictionary("tally")
        return _parse_tally(xml)

    if name == "list_sources":
        tally_xml = dictionary("tally")
        switcher_xml = dictionary("switcher")
        return _parse_source_list(tally_xml, switcher_xml)

    # ── Switcher ─────────────────────────────────────────────────────────
    if name == "get_switcher_state":
        if args.get("me") is not None:
            return _me_state(args["me"])
        xml = dictionary("switcher")
        return _parse_switcher_state(xml)

    if name == "switch_program":
        source, me = args["source"], args.get("me")
        prefix = _me_prefix(me)
        resp = _send(f"{prefix}_a_row_named_input", source)
        if me is None:
            return f"Program cut to '{source}'. Response: {resp}"
        return (f"{_me_label(me)} program row set to '{source}'. Response: {resp}. "
                + _row_readback(prefix, "a", source) + _live_note(me))

    if name == "switch_preview":
        source, me = args["source"], args.get("me")
        prefix = _me_prefix(me)
        resp = _send(f"{prefix}_b_row_named_input", source)
        if me is None:
            return f"Preview set to '{source}'. Response: {resp}"
        return (f"{_me_label(me)} preview row set to '{source}'. Response: {resp}. "
                + _row_readback(prefix, "b", source) + _live_note(me))

    if name == "auto_transition":
        me = args.get("me")
        prefix = _me_prefix(me)
        _refuse_in_effect_mode(me, "an auto transition")
        resp = _send(f"{prefix}_background_auto")
        if me is None:
            return f"Auto transition executed. Response: {resp}"
        return f"{_me_label(me)} auto transition executed. Response: {resp}." + _live_note(me)

    if name == "cut_transition":
        me = args.get("me")
        prefix = _me_prefix(me)
        _refuse_in_effect_mode(me, "a cut")
        resp = _send(f"{prefix}_background_take")
        if me is None:
            return f"Cut transition executed. Response: {resp}"
        return f"{_me_label(me)} cut transition executed. Response: {resp}." + _live_note(me)

    if name == "set_transition_effect":
        effect = args["effect"].lower()
        me = args.get("me")
        prefix = _me_prefix(me)
        _refuse_in_effect_mode(me, "choosing a transition effect")
        where = "" if me is None else f" on {_me_label(me)}"
        if effect in ("fade", "dissolve"):
            resp = _send(f"{prefix}_background_select_index", "0")  # index 0 = fade; select_fade is a no-op from a file effect on a Vizion
            seen = _await_fade(prefix, "true")
            check = ("Confirmed fade selected." if seen == "true" else
                     f"WARNING: the unit reports fade={seen!r} after selecting preset 0; check the effect before relying on it.")
            return f"Transition effect set to fade/dissolve{where}. Response: {resp}. {check}"
        elif effect == "cut":
            # Verified live (Mini S Main, Vizion M/E): select_fade is void and ignores its value, so sending
            # "false" does nothing, and from a file effect it does nothing at all on a Vizion. select_index 0
            # selects fade from anywhere; cut is the preset just before fade, and stepping back from cut stays
            # on cut.
            _send(f"{prefix}_background_select_index", "0")
            seen = _await_fade(prefix, "true")
            if seen != "true":
                return (
                    f"WARNING: the unit reports fade={seen!r} after selecting preset 0, so the step back to cut was "
                    f"NOT sent (from an unknown effect it could land on the wrong one). The effect{where} is now "
                    "fade or unknown; check it."
                )
            resp = _send(f"{prefix}_background_select_prev")
            seen = _await_fade(prefix, "false")
            check = ("Confirmed cut selected." if seen == "false" else
                     f"WARNING: the unit reports fade={seen!r} after stepping back; check the effect before relying on it.")
            return f"Transition effect set to cut{where}. Response: {resp}. {check}"
        else:
            # File-based effect: look it up in this unit's effect bin and select that preset
            index, label = _resolve_effect(args["effect"], prefix if me is not None else "main")
            resp = _send(f"{prefix}_background_select_index", str(index))
            return f"Transition effect '{label}' selected{where} (preset {index}). Response: {resp}"

    if name == "ai_calibration":
        me, action, confirm = args.get("me"), str(args.get("action", "")).lower(), bool(args.get("confirm", False))
        if me is None:
            raise ValueError("ai_calibration needs an M/E number ('me'). Nothing was sent.")
        if action not in ("start", "stop", "reset"):
            raise ValueError(f"Action must be start, stop or reset, not {args.get('action')!r}. Nothing was sent.")
        prefix = _me_prefix(me)
        if not _airr_loaded(me):
            raise ValueError(
                f"{_me_label(me)} has no Vizion AI/R effect loaded (its background effect is "
                f"'{_me_effect(me) or 'none'}'), so there is nothing to calibrate. Nothing was sent."
            )
        hazards = []
        if action == "reset":
            hazards.append("reset throws away the camera training, which must then be done again")
        if action in ("start", "reset"):
            on_air = _feeds_main_program(me)
            if on_air:
                hazards.append(f"{_me_label(me)} is on Main program, so this would show on air")
            elif on_air is None:
                hazards.append(f"the tally could not be read, so it is unknown whether {_me_label(me)} is on Main program")
        if hazards and not confirm:
            raise ValueError(
                "Not sent: " + "; and ".join(hazards) + ". Repeat with confirm=true if you are sure. Nothing was sent."
            )
        resp = _send(f"{prefix}_c_ai_{action}_calibration")
        out = f"AI/R calibration {action} sent to {_me_label(me)}. Response: {resp}. "
        if action in ("start", "stop"):
            want = "true" if action == "start" else "false"
            deadline = time.monotonic() + READBACK_TIMEOUT
            while True:
                time.sleep(READBACK_DELAY)
                value = _state_value(f"{prefix}_c_ai_calibration_state")
                if value == want or time.monotonic() >= deadline:
                    break
            if value == want:
                out += "Confirmed: " + ("calibrating" if want == "true" else "not calibrating") + "."
            else:
                out += f"WARNING: calibration state reads {value!r} after {action}; check the unit before repeating."
        if action == "start":
            out += " Pan and zoom the camera through the scene, then stop. Train before enabling Talent in Front or placing inserts."
        if action == "reset":
            out += " The camera must be trained again before inserts will track."
        return out + _live_note(me)

    if name == "set_me_row":
        me, row, source = args.get("me"), str(args.get("row", "")).lower(), args["source"]
        if me is None:
            raise ValueError("set_me_row needs an M/E number ('me'). Nothing was sent.")
        if row not in ("a", "b", "c", "d"):
            raise ValueError(f"Row must be a, b, c or d, not {args.get('row')!r}. Nothing was sent.")
        prefix = _me_prefix(me)
        resp = _send(f"{prefix}_{row}_row_named_input", source)
        out = f"{_me_label(me)} {row.upper()} row set to '{source}'. Response: {resp}. " + _row_readback(prefix, row, source)
        if _is_effect_mode(me):
            out += " Note: this M/E is in Effect mode, so this assigns a layer of the effect (it is not a program/preview change)."
        return out + _live_note(me)

    # ── DSK ──────────────────────────────────────────────────────────────
    if name in ("dsk_on", "dsk_off"):
        dsk = args["dsk"]
        want_on = name == "dsk_on"
        me = args.get("me")
        if me is not None:
            prefix = _me_prefix(me)
            if dsk < 1:
                raise ValueError("KEY numbers start at 1. Nothing was sent.")
            err = _check_shortcut(f"{prefix}_dsk{dsk}_take")  # validate BEFORE reading state
            if err:
                raise ValueError(err)
            if _key_is_on(prefix, dsk) == want_on:
                return f"KEY{dsk} on {_me_label(me)} is already {'on' if want_on else 'off'} air. Nothing sent."
            resp = _send(f"{prefix}_dsk{dsk}_take")
            return (
                f"KEY{dsk} on {_me_label(me)} {'brought on' if want_on else 'taken off'} air. Response: {resp}. "
                + _key_readback(prefix, dsk, want_on) + _live_note(me)
            )
        _check_dsk(dsk)
        err = _check_shortcut(f"main_dsk{dsk}_take")  # validate BEFORE reading state, so no gap before the take
        if err:
            raise ValueError(err)
        if _dsk_is_on(dsk) == want_on:
            return f"DSK{dsk} is already {'on' if want_on else 'off'} air. Nothing sent."
        resp = _send(f"main_dsk{dsk}_take")
        return (
            f"DSK{dsk} {'brought on' if want_on else 'taken off'} air. Response: {resp}. "
            + _dsk_readback(dsk, want_on)
        )

    if name == "dsk_auto":
        dsk = args["dsk"]
        me = args.get("me")
        if me is not None:
            prefix = _me_prefix(me)
            if dsk < 1:
                raise ValueError("KEY numbers start at 1. Nothing was sent.")
            resp = _send(f"{prefix}_dsk{dsk}_auto")
            return f"KEY{dsk} auto transition on {_me_label(me)}. Response: {resp}." + _live_note(me)
        _check_dsk(dsk)
        resp = _send(f"main_dsk{dsk}_auto")
        return f"DSK{dsk} auto transition. Response: {resp}"

    # ── Recording ────────────────────────────────────────────────────────
    if name == "start_record":
        recorder = args.get("recorder", 1)
        shortcut_name = _record_shortcut(recorder)
        resp = _send(shortcut_name, "1")
        return f"Recorder {recorder} start sent. Response: {resp}"

    if name == "stop_record":
        recorder = args.get("recorder", 1)
        shortcut_name = _record_shortcut(recorder)
        resp = _send(shortcut_name, "0")
        return f"Recorder {recorder} stop sent. Response: {resp}"

    if name == "get_record_state":
        recorder = args.get("recorder", 1)
        shortcut_name = _record_shortcut(recorder)
        return _get_shortcut_state(shortcut_name, f"Recording (recorder {recorder})")

    # ── Streaming ────────────────────────────────────────────────────────
    if name == "start_stream":
        resp = _send("streaming_toggle", "1")
        return f"Stream start sent. Response: {resp}"

    if name == "stop_stream":
        resp = _send("streaming_toggle", "0")
        return f"Stream stop sent. Response: {resp}"

    if name == "get_stream_state":
        return _get_shortcut_state("streaming_toggle", "Streaming")

    # ── Fade to Black ────────────────────────────────────────────────────
    if name == "fade_to_black":
        _main_only(args, "fade_to_black")
        resp = _send("main_ftb_auto")
        return f"Fade to black executed. Response: {resp}"

    if name == "take_to_black":
        _main_only(args, "take_to_black")
        resp = _send("main_ftb_take")
        return f"Take to black executed. Response: {resp}"

    # ── Audio mixer ──────────────────────────────────────────────────────
    if name == "get_audio_state":
        mixer_xml = dictionary("audiomixer")
        state_xml = dictionary("shortcut_states")
        return _parse_audio_state(mixer_xml, state_xml)

    if name == "set_audio_mute":
        channel = args["channel"]
        mute_val = "true" if args["mute"] else "false"
        resp = _send(f"{channel}_mute", mute_val)
        state = "muted" if args["mute"] else "unmuted"
        return f"Channel '{channel}' {state}. Response: {resp}"

    if name == "set_audio_volume":
        channel = args["channel"]
        volume = args["volume"]
        if not -100 <= volume <= 20:  # dB; a slip like 100 would be +100 dB
            raise ValueError(f"Volume {volume} dB is outside the sane range -100..+20. Nothing was sent.")
        resp = _send(f"{channel}_volume", str(volume))
        return f"Channel '{channel}' volume set to {volume}. Response: {resp}"

    # ── DDR ──────────────────────────────────────────────────────────────
    if name == "get_ddr_status":
        ddr = args["ddr"]
        xml = dictionary("ddr_timecode")
        return _parse_ddr_status(xml, ddr, _ddr_flags(ddr))

    if name.startswith("ddr_"):
        _check_index("ddr", args["ddr"], capabilities().get("switcher", {}).get("ddrs"))

    if name == "ddr_play":
        ddr = args["ddr"]
        resp = _send(f"ddr{ddr}_play")
        return f"DDR{ddr} play. Response: {resp}"

    if name == "ddr_stop":
        ddr = args["ddr"]
        resp = _send(f"ddr{ddr}_stop")
        return f"DDR{ddr} stop. Response: {resp}"

    if name == "ddr_set_loop":
        ddr = args["ddr"]
        val = "true" if args["enabled"] else "false"
        resp = _send(f"ddr{ddr}_loop_mode_toggle", val)
        state = "enabled" if args["enabled"] else "disabled"
        return f"DDR{ddr} loop {state}. Response: {resp}"

    if name == "ddr_set_autoplay":
        ddr = args["ddr"]
        val = "true" if args["enabled"] else "false"
        resp = _send(f"ddr{ddr}_autoplay_mode_toggle", val)
        state = "enabled" if args["enabled"] else "disabled"
        return f"DDR{ddr} autoplay {state}. Response: {resp}"

    # ── Media browser ─────────────────────────────────────────────────────
    if name == "browse_media":
        path = args.get("path", "")
        key = f"filebrowser:{path}" if path else "filebrowser"
        xml = dictionary(key)
        return _parse_filebrowser(xml)

    # ── Macros ───────────────────────────────────────────────────────────
    if name == "list_macros":
        xml = dictionary("macros_list")
        return _parse_macros(xml)

    if name == "run_macro":
        macro_name = args["name"]
        resp = trigger("macro", macro_name)
        return f"Macro '{macro_name}' triggered. Response: {resp}"

    # ── Flowics (8-6) ────────────────────────────────────────────────────
    if name == "flowics_set_scene":
        _exactly_one("scene", scene=args.get("scene"), scene_id=args.get("scene_id"))
        resp = _send("framebuffer_flowics_scene", None, index=args["index"],
                     **_present(scene=args.get("scene"), scene_id=args.get("scene_id")))
        return f"Flowics scene set on buffer {args['index']}. Response: {resp}"

    if name == "flowics_set_text":
        _exactly_one("overlay", overlay=args.get("overlay"), overlay_id=args.get("overlay_id"))
        resp = _send("framebuffer_flowics_set_text", args["value"], index=args["index"],
                     control=args["control"],
                     **_present(overlay=args.get("overlay"), overlay_id=args.get("overlay_id")))
        return f"Flowics text '{args['control']}' set. Response: {resp}"

    if name == "flowics_overlay":
        _exactly_one("overlay", overlay=args.get("overlay"), overlay_id=args.get("overlay_id"))
        resp = _send("framebuffer_flowics_overlay", None, index=args["index"],
                     transition=args["transition"],
                     **_present(overlay=args.get("overlay"), overlay_id=args.get("overlay_id")))
        return f"Flowics overlay transition '{args['transition']}' sent. Response: {resp}"

    if name == "flowics_take_all_out":
        resp = _send("framebuffer_flowics_take_all_out", None, index=args["index"])
        return f"Flowics overlays taken out on buffer {args['index']}. Response: {resp}"

    # ── Layer Z / apply-to-comp (8-6) ────────────────────────────────────
    if name == "set_layer_z":
        if args.get("relative"):
            # Observed on a Mini S (8-6): the delta shortcut moves Z by -0.01 x the value sent
            # (sending 1 gave -0.01, -1 gave +0.01, 5 gave -0.05), so convert to real Z units.
            sent = format(round(-args["value"] * Z_DELTA_SCALE, 6), "g")
            resp = _send(f"{args['target']}_position_z_delta_value", sent)
        else:
            resp = _send(f"{args['target']}_position_z", str(args["value"]))
        verb = "moved by" if args.get("relative") else "set to"
        return f"Layer '{args['target']}' Z {verb} {args['value']}. Response: {resp}"

    if name == "apply_layer_to_comp":
        on = args.get("enabled", True)
        resp = _send(f"{args['target']}_apply_{args['aspect']}_to_comp", "true" if on else "false")
        return f"Layer '{args['target']}' apply-{args['aspect']}-to-comp {'on' if on else 'off'}. Response: {resp}"

    # ── Raw / advanced ───────────────────────────────────────────────────
    if name == "send_shortcut":
        sc_name = args["name"]
        value = args.get("value")
        extra = args.get("params") or {}
        reserved = {"name", "value"} & set(extra)
        if reserved:
            raise ValueError(f"params cannot contain {', '.join(sorted(reserved))}; use the top-level fields.")
        caps = capabilities()
        level, why = discovery.classify(sc_name, (caps.get("shortcuts") or {}).get(sc_name))
        if level == "blocked" and os.environ.get("TRICASTER_ALLOW_UNSAFE") != "1":
            raise ValueError(f"'{sc_name}' is blocked: {why}. Nothing was sent.")
        if level == "confirm" and not args.get("force"):
            raise ValueError(
                f"'{sc_name}' needs explicit confirmation: {why}. If you are sure, repeat with force=true. "
                "Nothing was sent."
            )
        resp = shortcut(sc_name, value, **extra) if args.get("force") else _send(sc_name, value, **extra)
        return f"Shortcut '{sc_name}' sent. Response: {resp}"

    if name == "get_dictionary":
        return dictionary(args["key"])

    if name == "get_datalink":
        return datalink_get_all()

    if name == "set_datalink":
        resp = datalink_set(args["key"], args["value"])
        return f"DataLink '{args['key']}' set to '{args['value']}'. Response: {resp}"

    return f"Unknown tool: {name}"


# ---------------------------------------------------------------------------
# XML parsing helpers
# ---------------------------------------------------------------------------

def _get_shortcut_state(shortcut_name: str, label: str) -> str:
    """Read a single shortcut value from shortcut_states."""
    try:
        xml = dictionary("shortcut_states")
        root = ET.fromstring(xml)
        for el in root:
            if el.get("name") == shortcut_name:
                val = el.get("value", "unknown")
                state = "active" if val not in ("0", "false", "") else "inactive"
                return f"{label}: {state} (raw value: {val!r})"
        return f"{label}: unknown (shortcut '{shortcut_name}' not found in shortcut_states)"
    except ET.ParseError:
        return f"{label}: parse error reading shortcut_states"


def _parse_tally(xml: str) -> str:
    """Parse tally XML and return a readable summary."""
    try:
        root = ET.fromstring(xml)
        on_pgm = [c.get("name") for c in root if c.get("on_pgm") == "true"]
        on_prev = [c.get("name") for c in root if c.get("on_prev") == "true"]
        lines = [
            "=== Tally State ===",
            f"On Program: {', '.join(on_pgm) if on_pgm else '(none)'}",
            f"On Preview: {', '.join(on_prev) if on_prev else '(none)'}",
        ]
        return "\n".join(lines)
    except ET.ParseError:
        return xml


def _parse_source_list(tally_xml: str, switcher_xml: str) -> str:
    """List all sources from tally, annotated with friendly labels from the switcher."""
    # Build label map from switcher XML: physical_input_number → iso_label
    labels: dict[str, str] = {}
    try:
        sw_root = ET.fromstring(switcher_xml)
        for inp in sw_root.findall(".//physical_input"):
            phys = inp.get("physical_input_number", "").lower()
            label = inp.get("iso_label", "")
            if phys and label:
                labels[phys] = label
    except ET.ParseError:
        pass

    try:
        root = ET.fromstring(tally_xml)
        sources = [c.get("name") for c in root if c.get("name")]
        if not sources:
            return "No sources found.\n\nRaw:\n" + tally_xml
        lines = ["=== Available Sources ==="]
        for s in sources:
            label = labels.get(s, "")
            suffix = f"  ({label})" if label else ""
            lines.append(f"  {s}{suffix}")
        return "\n".join(lines)
    except ET.ParseError:
        return tally_xml


def _parse_switcher_state(xml: str) -> str:
    """Parse switcher XML into a human-readable summary.

    The TriCaster returns <switcher_update main_source="INPUT3" preview_source="INPUT5" effect="...">
    with a <tbar position="..."> child and <switcher_overlays> for DSK layers.
    """
    try:
        root = ET.fromstring(xml)

        pgm = root.get("main_source", "(unknown)")
        prev = root.get("preview_source", "(unknown)")
        effect = root.get("effect", "") or "cut"

        tbar_el = root.find(".//tbar")
        tbar = tbar_el.get("position", "(unknown)") if tbar_el is not None else "(unknown)"

        lines = [
            "=== Switcher State ===",
            f"Program:    {pgm}",
            f"Preview:    {prev}",
            f"Effect:     {effect}",
            f"T-bar:      {tbar}",
        ]

        # Input labels (friendly names assigned in TriCaster)
        labels = {}
        for inp in root.findall(".//physical_input"):
            phys = inp.get("physical_input_number", "")
            label = inp.get("iso_label", "")
            if phys and label:
                labels[phys.lower()] = label
        if labels:
            lines.append("\nInput Labels:")
            for k, v in labels.items():
                lines.append(f"  {k}: {v}")

        # DSK overlay sources
        for i, ov in enumerate(root.findall(".//switcher_overlays/overlay"), 1):
            src = ov.get("source", "")
            eff = ov.get("effect", "") or "cut"
            tbar_ov = ov.find(".//tbar")
            pos = tbar_ov.get("position", "0") if tbar_ov is not None else "0"
            if src:
                lines.append(f"Overlay {i}: {src} (effect={eff}, tbar={pos})")

        return "\n".join(lines)
    except ET.ParseError:
        return xml


def _parse_audio_state(mixer_xml: str, state_xml: str) -> str:
    """Build audio state from audiomixer (channel names) + shortcut_states (mute/volume values)."""
    # Build display-name map from audiomixer
    display_names: dict[str, str] = {}
    try:
        mixer_root = ET.fromstring(mixer_xml)
        for el in mixer_root.iter():
            name = el.get("name")
            display = el.get("display_name")
            if name and display:
                display_names[name.lower()] = display
    except ET.ParseError:
        pass

    # Extract mute/volume from shortcut_states
    mutes: dict[str, str] = {}
    volumes: dict[str, str] = {}
    try:
        state_root = ET.fromstring(state_xml)
        for el in state_root:
            sc = el.get("name", "")
            val = el.get("value", "")
            if sc.endswith("_mute"):
                ch = sc[: -len("_mute")]
                mutes[ch] = val
            elif sc.endswith("_volume"):
                ch = sc[: -len("_volume")]
                volumes[ch] = val
    except ET.ParseError:
        pass

    if not mutes and not volumes:
        return "Audio state unavailable (could not parse shortcut_states)"

    lines = ["=== Audio Mixer State ==="]
    all_channels = sorted(set(mutes) | set(volumes))
    for ch in all_channels:
        label = display_names.get(ch.lower(), ch)
        mute_val = mutes.get(ch, "")
        vol_val = volumes.get(ch, "")
        mute_str = "MUTED" if mute_val in ("true", "1") else "unmuted" if mute_val else ""
        vol_str = f"vol={vol_val}" if vol_val else ""
        parts = [p for p in [mute_str, vol_str] if p]
        lines.append(f"  {label} ({ch}): {', '.join(parts) if parts else '(no data)'}")

    return "\n".join(lines)


def _ddr_flags(ddr: int) -> dict[str, str]:
    """Play/loop/autoplay/playlist state for one DDR, from shortcut_states (empty if unavailable)."""
    wanted = {
        f"ddr{ddr}_play": "play", f"ddr{ddr}_stop": "stop", f"ddr{ddr}_loop_mode_toggle": "loop",
        f"ddr{ddr}_autoplay_mode_toggle": "autoplay", f"ddr{ddr}_playlist_mode_toggle": "playlist",
    }
    try:
        root = ET.fromstring(dictionary("shortcut_states"))
    except ET.ParseError:
        return {}
    return {wanted[el.get("name")]: el.get("value", "") for el in root if el.get("name") in wanted}


def _parse_ddr_status(xml: str, ddr: int, flags: dict[str, str] | None = None) -> str:
    """Parse ddr_timecode XML for a specific DDR.

    Real structure: <timecode><ddr1 clip_seconds_elapsed="0" clip_seconds_remaining="5" ... /></timecode>
    """
    try:
        root = ET.fromstring(xml)
        ddr_el = root.find(f"ddr{ddr}")
        if ddr_el is None:
            return f"DDR{ddr} not found in timecode response (may have no clip loaded).\n\nRaw:\n{xml}"

        elapsed = float(ddr_el.get("clip_seconds_elapsed", 0))
        remaining = float(ddr_el.get("clip_seconds_remaining", 0))
        duration = float(ddr_el.get("file_duration", 0))
        speed = ddr_el.get("play_speed", "0")
        num_clips = ddr_el.get("num_clips", "")
        clip_index = ddr_el.get("clip_index", "")
        framerate = ddr_el.get("clip_framerate", "")

        # play_speed is the playback RATE (1 = normal), not whether the clip is running; a stopped
        # DDR still reports speed 1. The real play state is the ddr{n}_play shortcut state.
        flags = flags or {}
        if flags.get("play") == "true":
            state = "playing"
        elif flags.get("play") == "false":
            state = "stopped"
        else:
            state = "unknown (play state not reported)"

        def fmt_time(s: float) -> str:
            m, sec = divmod(int(s), 60)
            return f"{m}:{sec:02d}"

        lines = [
            f"=== DDR{ddr} Status ===",
            f"  State:     {state} (rate={speed}x)",
            f"  Position:  {fmt_time(elapsed)} elapsed / {fmt_time(remaining)} remaining",
            f"  Duration:  {fmt_time(duration)}",
        ]
        if num_clips:
            lines.append(f"  Playlist:  clip {clip_index} of {num_clips}")
        if framerate:
            lines.append(f"  Framerate: {framerate}")
        modes = [f"{label}={'on' if flags[k] == 'true' else 'off'}"
                 for k, label in (("loop", "loop"), ("autoplay", "autoplay"), ("playlist", "playlist")) if k in flags]
        if modes:
            lines.append("  Modes:     " + ", ".join(modes))
        return "\n".join(lines)
    except ET.ParseError:
        return xml


def _parse_filebrowser(xml: str) -> str:
    """Parse filebrowser XML into a readable file list.

    Real structure: <media><clips><file path="d:\\..." name="River Bridge" /></clips></media>
    """
    try:
        root = ET.fromstring(xml)
        lines = ["=== Media Browser ==="]

        # Group files by their parent folder
        current_folder = ""
        for el in root.iter("file"):
            name = el.get("name", "")
            path = el.get("path", "")
            if not name:
                continue
            folder = path.rsplit("\\", 1)[0] if "\\" in path else ""
            if folder != current_folder:
                current_folder = folder
                lines.append(f"\n  [{folder}]" if folder else "\n  [root]")
            lines.append(f"    {name}")

        if len(lines) == 1:
            lines.append("(No media files found)")
        return "\n".join(lines)
    except ET.ParseError:
        return xml


def _parse_macros(xml: str) -> str:
    """Parse macros_list XML into a readable list."""
    try:
        root = ET.fromstring(xml)
        macros = []
        for m in root.iter("macro"):
            macro_name = m.get("name", "")
            macro_id = m.get("identifier") or m.get("id", "")  # real units use "identifier"
            macros.append(f"  {macro_name} (id: {macro_id})")
        if not macros:
            return "No macros found, or unexpected XML format.\n\nRaw:\n" + xml
        return "=== Available Macros ===\n" + "\n".join(macros)
    except ET.ParseError:
        return xml


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

async def main():
    async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
