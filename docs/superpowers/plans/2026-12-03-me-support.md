# M/E and AI/R Support Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the TriCaster MCP drive M/Es (V1..Vn) and Vizion AI/R through an optional `me` argument, plus two new tools.

**Architecture:** One helper maps `me` to a shortcut prefix (`main` when omitted, else `v{n}`); existing handlers swap their hard-coded `main_` strings for it. M/E state is read from `shortcut_states` (rows, keys) and the `switcher` dictionary (effect path). Main's code paths and shortcut names must stay byte-identical when `me` is omitted.

**Tech Stack:** Python 3, `mcp` lib, stdlib `unittest` (`python -m unittest discover -s tests`), single module `server.py` plus `discovery.py`.

**Spec:** `docs/superpowers/specs/2026-12-03-me-support-design.md`

## Global Constraints

- `me` omitted = Main, sending exactly the shortcut names sent today (regression-tested).
- `me` is an integer 1..N where N = number of `V` inputs in `capabilities()["switcher"]["virtual_inputs"]`; maps to prefix `v{n}`. Anything else is a `ValueError` and nothing is sent.
- Tools gaining `me`: switch_program, switch_preview, auto_transition, cut_transition, set_transition_effect, list_transition_effects, dsk_on, dsk_off, dsk_auto, get_switcher_state.
- New tools, and only these: `set_me_row(me, row a|b|c|d, source)` and `ai_calibration(me, action start|stop|reset, confirm)`.
- `fade_to_black` and `take_to_black` stay Main-only; passing `me` is a `ValueError`.
- Effect mode = the M/E's effect path (the `effect` attribute of `simulated_input V{n}` in the `switcher` dictionary) ends in `.liveset` (case-insensitive). In effect mode `auto_transition` and `cut_transition` are refused; row selection is allowed with a note.
- AI/R effect = that path contains `VizAR` (case-insensitive).
- `ai_calibration`: `reset` needs `confirm=true`; `start` and `reset` on an M/E that is on Main program (tally entry `v{n}` has `on_pgm="true"`) also need `confirm=true`.
- Responses for any `me` action say "M/E n" and, when the M/E is on Main program, that the change is live.
- Out of scope: Previz, Comps, loading LiveSets, switching M/E mode, copy-to-preview.
- Never commit `uv.lock`. Commit messages end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`. Do not push; the user pushes on request.
- Live testing: the Vizion is 10.10.13.147 (its V1 feeds Main program: never touch it; V2 holds a LiveSet), the Mini S is 10.10.13.128. Only change M/Es that are not on Main program, restore every value, never send anything to the TC2 (10.10.13.113), never send `*_reset_calibration` live.

## Review Focus

- `me` that is 0, negative, `True`, a string like `"2"`, or beyond the unit's count (Mini `me=5`): rejected, nothing sent. (Task 1)
- Row set where the unit reports something else (bad source name, linked row moved it): warning, not silence. (Task 2)
- An M/E that feeds Main program: response says the change is live. (Task 2)
- Auto/cut on an effect-mode M/E; `me` on fade_to_black; `reset` without `confirm`: refused, nothing sent. (Tasks 3 and 6)
- KEY already in the requested state: "nothing sent", no toggle. (Task 4)

---

### Task 1: `me` argument plumbing and test fixtures

**Files:**
- Modify: `server.py` (helpers near `_check_dsk`, ~line 334; tool schemas in `list_tools`)
- Modify: `tests/test_server.py` (fake device)
- Test: `tests/test_server.py`

**Interfaces:**
- Produces: `ME_PROP: dict` (JSON-schema property `{"type":"integer","minimum":1,"description":...}`), reused by every tool schema in later tasks.
- Produces: `_me_prefix(me: int | None) -> str` ("main" or "v{n}"; raises `ValueError` as per constraints).
- Produces: `_me_label(me: int | None) -> str` ("Main" or "M/E n").
- Produces (tests): the fake device in `ServerTools.setUp` serves `shortcut_states` from a dict `self.states: dict[str,str]` (replacing the hard-coded ddr1 XML; keep ddr1 keys in the default dict so existing tests pass), `tally` from `self.tally: dict[str,tuple[bool,bool]]` (name -> (on_pgm, on_prev)), and a `switcher` dictionary whose `simulated_input` entries cover V1..V4 with `self.me_effects: dict[int,str]`. The cached capabilities fixture lists `virtual_inputs: ["V1","V2","V3","V4"]`.

- [ ] **Step 1: Write failing tests** `test_me_prefix_accepts_valid`, `test_me_prefix_rejects_bad_values` (parametrize over `0, -1, True, "2", 5, 2.0`; assert `ValueError` and `self.sent == []` after calling `server._handle("switch_program", {"source":"input1","me":bad})` for the handler-level case), `test_main_unchanged_when_me_omitted` (`switch_program` sends `main_a_row_named_input`).
- [ ] **Step 2: Run** `python -m unittest tests.test_server -v`; expect the new tests to fail (`_me_prefix` undefined).
- [ ] **Step 3: Implement** `ME_PROP`, `_me_prefix`, `_me_label` in `server.py`; refactor the fake device as described in Interfaces. Reject `bool` explicitly (it is an `int` subclass).
- [ ] **Step 4: Run** the full suite (`python -m unittest discover -s tests`); expect all pass.
- [ ] **Step 5: Commit** `git add server.py tests/test_server.py && git commit -m "Add me argument validation and fake M/E device"`.

### Task 2: Program and preview on an M/E, with read-back and live note

**Files:**
- Modify: `server.py` (`switch_program`/`switch_preview` handlers ~line 1137, their schemas ~line 559-595, new helpers beside `_dsk_readback`)
- Test: `tests/test_server.py`

**Interfaces:**
- Consumes: `_me_prefix`, `ME_PROP`, `_me_label` (Task 1).
- Produces: `_state_value(name: str) -> str | None` (one `shortcut_states` lookup, `None` if absent).
- Produces: `_row_readback(prefix: str, row: str, wanted: str) -> str` (polls `{prefix}_{row}_row_named_input` using `READBACK_DELAY`/`READBACK_TIMEOUT`; compares case-insensitively; returns "Confirmed: ..." or "WARNING: unit reports '<x>' ..., a linked row or a bad source name may be the cause").
- Produces: `_feeds_main_program(me: int) -> bool` (tally dictionary, entry `name == f"v{me}"`, `on_pgm == "true"`; `False` if the tally cannot be read).
- Produces: `_live_note(me: int | None) -> str` ("" for Main or an off-air M/E; otherwise "This M/E is on Main program, so the change is live.").

- [ ] **Step 1: Write failing tests**: `test_switch_program_me_sends_v_prefix` (`me=2` -> `("v2_a_row_named_input", {"value":"input1"})`); `test_switch_preview_me_sends_b_row`; `test_row_readback_confirms` (states `v2_a_row_named_input="INPUT1"` -> output contains "Confirmed"); `test_row_readback_warns_on_mismatch` (state stays `DDR1` -> output contains "WARNING" and "DDR1"); `test_live_note_when_me_on_main_program` (tally `v2=(True,False)` -> output contains "live"); `test_no_live_note_for_main_or_off_air_me`.
- [ ] **Step 2: Run** the new tests; expect failures.
- [ ] **Step 3: Implement** the helpers and wire `me` into both handlers and schemas (`"me": ME_PROP`). Main (no `me`) must not add read-back or a tally call.
- [ ] **Step 4: Run** the full suite; expect all pass.
- [ ] **Step 5: Commit** `git commit -am "Program and preview on M/Es with read-back"` (add the test file too).

### Task 3: Transitions and effects on an M/E

**Files:**
- Modify: `server.py` (`auto_transition`, `cut_transition`, `set_transition_effect`, `list_transition_effects`, `fade_to_black`, `take_to_black` handlers ~lines 1094-1172 and 1226-1232; `_file_effects`, `_resolve_effect` ~line 374-405; schemas)
- Test: `tests/test_server.py`

**Interfaces:**
- Consumes: `_me_prefix`, `_live_note`, `ME_PROP`.
- Produces: `_me_effect(me: int) -> str` (effect path from the `switcher` dictionary's `simulated_input V{me}`, "" if none).
- Produces: `_is_effect_mode(me: int) -> bool` (path endswith `.liveset`, case-insensitive).
- Produces: `_file_effects(switcher: str = "main") -> list[str]` and `_resolve_effect(query: str, switcher: str = "main")` (the effect bin of `<switcher name="main"|"v{n}">`; defaults keep Main behaviour).
- Produces: `_main_only(args: dict, tool: str) -> None` (raises `ValueError` "<tool> is Main-only; M/Es have no fade to black. Nothing was sent." when `args.get("me") is not None`).

- [ ] **Step 1: Write failing tests**: `test_auto_and_cut_me_send_v_prefix` (`v2_background_auto`, `v2_background_take`); `test_auto_cut_refused_in_effect_mode` (`me_effects[2]` ends `.liveset` -> `ValueError`, `self.sent == []`); `test_cut_effect_me_sequence` (`v2_background_select_fade` then `v2_background_select_prev`); `test_effect_by_name_uses_m_e_bin` (fixture bin for `v2` ordered differently from main; assert the index follows the `v2` bin); `test_fade_to_black_rejects_me`; `test_take_to_black_rejects_me`; `test_list_transition_effects_me`.
- [ ] **Step 2: Run** the new tests; expect failures.
- [ ] **Step 3: Implement** the helpers and replace the `main_background_*` strings with `f"{prefix}_background_*"` in the four handlers; extend the fake `switcher_ui_effects` with a `v2` bin. Keep `main` default identical.
- [ ] **Step 4: Run** the full suite; expect all pass (existing effect/cut tests unchanged).
- [ ] **Step 5: Commit** `git commit -am "Transitions and effects on M/Es; Main-only guards"`.

### Task 4: KEY (DSK) control on an M/E

**Files:**
- Modify: `server.py` (`dsk_on`/`dsk_off`/`dsk_auto` handlers ~line 1175-1195, schemas, new helper beside `_dsk_is_on`)
- Test: `tests/test_server.py`

**Interfaces:**
- Consumes: `_me_prefix`, `_state_value`, `_live_note`, `_dsk_readback` pattern.
- Produces: `_key_is_on(prefix: str, key: int) -> bool` (reads `{prefix}_dsk{key}_value` via `_state_value`; `<=0.01` off, `>=0.99` on, otherwise `ValueError` "mid-transition"; missing state -> `ValueError`).
- Produces: `_key_readback(prefix: str, key: int, want_on: bool) -> str` (same polling and wording as `_dsk_readback`, saying "KEY n" when prefix is not `main`).

- [ ] **Step 1: Write failing tests**: `test_dsk_on_me_takes_v_key` (`v2_dsk1_value="0"`; `dsk_on {"dsk":1,"me":2}` sends `v2_dsk1_take`; fake flips the state; output contains "Confirmed" and "KEY1"); `test_dsk_on_me_already_on_sends_nothing`; `test_dsk_off_me_readback_warns_when_not_changed`; `test_dsk_auto_me_sends_v_auto`; `test_dsk_me_bad_key_rejected_by_catalog` (e.g. `dsk=9`: `ValueError`, nothing sent); `test_dsk_main_path_unchanged` (existing Main tests still pass).
- [ ] **Step 2: Run** the new tests; expect failures.
- [ ] **Step 3: Implement** helpers; in the three handlers branch on `me is None` to keep the Main code path exactly as is, else use the M/E path (validate `{prefix}_dsk{n}_take` in the catalog before reading state, as Main does).
- [ ] **Step 4: Run** the full suite; expect all pass.
- [ ] **Step 5: Commit** `git commit -am "KEY control on M/Es with read-back"`.

### Task 5: `set_me_row` and M/E state

**Files:**
- Modify: `server.py` (new tool schema + handler; `get_switcher_state` handler ~line 1133 and schema ~line 551)
- Test: `tests/test_server.py`

**Interfaces:**
- Consumes: `_me_prefix`, `_row_readback`, `_live_note`, `_is_effect_mode`, `_me_effect`, `_key_is_on`, `_state_value`.
- Produces: tool `set_me_row` (`me` required, `row` enum `a|b|c|d`, `source` string) sending `v{n}_{row}_row_named_input`, with row read-back; in effect mode the response adds "this assigns a layer of the effect".
- Produces: `_airr_loaded(me: int) -> bool` (`_me_effect(me)` contains `vizar`, case-insensitive).
- Produces: `_me_state(me: int) -> str` — multi-line summary: A (program row), B (preview row), C and D when their state is non-empty, effect path, "Mode: mix|effect", "AI/R effect loaded: yes|no" (path contains `VizAR`), calibration state (`v{n}_c_ai_calibration_state`) only when AI/R is loaded, each KEY 1..4 on/off (skip keys whose state is absent), and the live note.
- `get_switcher_state` with `me` returns `_me_state(me)`; without `me` it returns today's output.

- [ ] **Step 1: Write failing tests**: `test_set_me_row_sends_row_shortcut_and_reads_back` (rows `a`, `c`); `test_set_me_row_rejects_bad_row`; `test_set_me_row_effect_mode_note`; `test_me_state_mix_mode` (assert "Mode: mix", "AI/R effect loaded: no", A/B values); `test_me_state_airr` (effect path `...\VizAR\VizAR.liveset` -> "Mode: effect", "AI/R effect loaded: yes", calibration line); `test_get_switcher_state_without_me_unchanged`.
- [ ] **Step 2: Run** the new tests; expect failures.
- [ ] **Step 3: Implement** as in Interfaces; register `set_me_row` in `list_tools` and make sure `call_tool` needs no change (it dispatches to `_handle`).
- [ ] **Step 4: Run** the full suite; expect all pass.
- [ ] **Step 5: Commit** `git commit -am "set_me_row tool and per-M/E state"`.

### Task 6: `ai_calibration`

**Files:**
- Modify: `server.py` (new tool schema + handler), `discovery.py` (`classify`)
- Test: `tests/test_server.py`, `tests/test_discovery.py`

**Interfaces:**
- Consumes: `_me_prefix`, `_airr_loaded` (Task 5), `_feeds_main_program`, `_state_value`, `READBACK_DELAY`, `READBACK_TIMEOUT`.
- Produces: tool `ai_calibration` (`me` required, `action` enum `start|stop|reset`, `confirm` boolean default false) sending `v{n}_c_ai_{start|stop|reset}_calibration`.
- `discovery.classify` returns `("confirm", ...)` for any name matching `_ai_reset_calibration`.

- [ ] **Step 1: Write failing tests**: `test_ai_calibration_refused_without_airr_effect` (nothing sent); `test_ai_calibration_start_stop_read_back` (fake flips `v2_c_ai_calibration_state`; output says calibrating / stopped and includes the next-step reminder "train before Talent in Front or inserts"); `test_ai_calibration_reset_needs_confirm` (nothing sent without it; sent with `confirm=True`); `test_ai_calibration_start_on_air_needs_confirm` (tally `v2` on program); `test_classify_reset_calibration_needs_confirm` in `tests/test_discovery.py`.
- [ ] **Step 2: Run** the new tests; expect failures.
- [ ] **Step 3: Implement** as in Interfaces. Poll `v{n}_c_ai_calibration_state` after start/stop; for reset, report the state without expecting a value.
- [ ] **Step 4: Run** the full suite; expect all pass.
- [ ] **Step 5: Commit** `git add server.py discovery.py tests && git commit -m "ai_calibration tool for Vizion AI/R"`.

### Task 7: Live verification, docs, wrap-up

**Files:**
- Modify: `README.md` (tools table; new "M/E and AI/R" section listing UI-only AI/R functions: Talent in Front, Remove Background, T-bar opacity)
- Modify: `docs/superpowers/specs/2026-12-03-me-support-design.md` (record verified results, mark unverified items)
- Modify: `server.py` / tests only if live checks show a bug (add a test first)

- [ ] **Step 1: Vizion live checks** (M/Es V3..V8 only; record start values first; restore after): row set + read-back on A, B, C; `v{n}_background_take` acts as a cut; `select_fade` then `select_prev` gives cut; `select_index` numbering per M/E bin; KEY take/auto and `_value` read-back; whether V5..V8 behave as M/Es; row-link propagation; `get_switcher_state(me=2)` against the VizAR M/E (read-only); `ai_calibration` refusal on a non-AI/R M/E (no send); on V2 only `start` then `stop` if the user is watching. Never `reset`.
- [ ] **Step 2: Mini live checks** (V1..V4, Main is on Input 1): same list minus AI/R; confirm `me=5` is rejected.
- [ ] **Step 3: Fix** anything found, test first, one commit per fix.
- [ ] **Step 4: Update README and the spec** with measured facts and what stayed unverified; run the full suite.
- [ ] **Step 5: Commit** docs and README (`git add README.md docs && git commit -m "Document M/E and AI/R support"`). Report results; ask before pushing.
