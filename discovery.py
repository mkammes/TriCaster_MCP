"""
Capability discovery for the TriCaster MCP server.

Pure parsing helpers (no network) so they can be tested against small XML
snippets. server.py fetches the XML and caches the results.

What each source tells us:
  /v1/version                        model, name, software version, session settings
  dictionary key `switcher`          the inputs / virtual inputs / overlays this unit
                                     actually has (counts differ per model)
  dictionary key `shortcuts_config`  every shortcut the *software* defines, with
                                     argument names. This is a catalog of what exists
                                     in the software, NOT of what hardware is installed:
                                     a Mini S lists input44 and out8 too.
"""

from __future__ import annotations

import difflib
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field


@dataclass
class Shortcut:
    name: str
    undocumented: bool = False
    internal_only: bool = False
    deprecated: bool = False
    shortcut_type: str | None = None  # type of the value the shortcut accepts
    state_type: str | None = None  # type of the state it reports
    arguments: dict[str, str] = field(default_factory=dict)  # shortcut_dictionary entries
    description: str = ""


def _flag(el: ET.Element) -> bool:
    return el.get("undocumented") == "true"


def _comment_text(el: ET.Element) -> str:
    """First XML comment inside an element, used as the shortcut description."""
    for child in el:
        if child.tag is ET.Comment:
            return " ".join((child.text or "").split())
    return ""


def _make(name: str, *elements: ET.Element) -> Shortcut:
    """Build a Shortcut from the element(s) that define it (suffix/shortcut, plus prefix)."""
    main = elements[0]
    sc = Shortcut(
        name=name,
        undocumented=any(_flag(e) for e in elements),
        internal_only=any(e.get("internal_only") == "true" for e in elements),
        deprecated=any(e.get("deprecated") == "true" for e in elements),
        shortcut_type=main.get("shortcut_type"),
        state_type=main.get("state_type"),
        description=_comment_text(main),
    )
    sd = main.find("shortcut_dictionary")
    if sd is not None:
        sc.arguments = {e.get("key", ""): e.get("type", "") for e in sd.iter("entry")}
    return sc


def parse_shortcuts_config(xml: str) -> dict[str, Shortcut]:
    """
    Expand shortcuts_config into {full_name: Shortcut}.

    The document has two shapes:
      <shortcut name="record_toggle" .../>                  -> one shortcut
      <group><prefix name="ddr1"/>..<suffix name="_play"/>  -> prefix x suffix
    """
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    root = ET.fromstring(xml, parser=parser)
    out: dict[str, Shortcut] = {}
    for el in root:
        if el.tag == "shortcut":
            name = el.get("name")
            if name:
                out[name] = _make(name, el)
        elif el.tag == "group":
            prefixes = [p for p in el if p.tag == "prefix"]
            suffixes = [s for s in el if s.tag in ("suffix", "shortcut")]
            for p in prefixes:
                for s in suffixes:
                    full = (p.get("name") or "") + (s.get("name") or "")
                    out[full] = _make(full, s, p)
    return out


def parse_version(xml: str) -> dict[str, str]:
    """Flatten /v1/version (<product_information>) into {tag: text}."""
    root = ET.fromstring(xml)
    return {el.tag: (el.text or "").strip() for el in root}


def _natural_key(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def parse_switcher(xml: str) -> dict:
    """
    Pull what this unit physically/virtually has out of the `switcher` dictionary.

    physical:  Input1.., BFR1.., DDR1_A.. (named by physical_input_number)
    simulated: V1.., DDR1, GFX1, preview, ... (named by simulated_input_number)
    """
    root = ET.fromstring(xml)
    physical = [e.get("physical_input_number", "") for e in root.iter("physical_input")]
    simulated = [e.get("simulated_input_number", "") for e in root.iter("simulated_input")]

    def pick(names: list[str], pattern: str) -> list[str]:
        return sorted((n for n in names if re.fullmatch(pattern, n)), key=_natural_key)

    overlays = root.find("switcher_overlays")
    return {
        "inputs": pick(physical, r"Input\d+"),
        "buffers": pick(physical, r"BFR\d+"),
        "ddrs": pick(simulated, r"DDR\d+"),
        "gfx": pick(simulated, r"GFX\d+"),
        "virtual_inputs": pick(simulated, r"V\d+"),
        # main-switcher overlay slots (DSK layers); entries with no source still count
        "overlay_slots": len(list(overlays)) if overlays is not None else 0,
        "all_physical": physical,
        "all_simulated": simulated,
    }


def suggest(name: str, known, n: int = 5) -> list[str]:
    """Closest known shortcut names, for 'did you mean' hints."""
    return difflib.get_close_matches(name, list(known), n=n, cutoff=0.6)
