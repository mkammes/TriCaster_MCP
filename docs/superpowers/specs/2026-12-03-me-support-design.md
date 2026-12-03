# M/E (mix/effect) support — design

Status: approved and built (branch me-support). Live results below.

## Intent
Let the MCP drive a TriCaster's M/Es (virtual inputs V1..Vn), both live (cut/auto inside an M/E that
Main is showing) and for set-up (build a look in an M/E that is not on air, check it, then take it to
Main). Prompted by a TriCaster Vizion, whose Main program is V1 (an M/E) and whose V2 holds a LiveSet:
today every tool is hard-wired to the main switcher, so what is *inside* an M/E can only be changed
through raw `send_shortcut`.

## Goals
- An optional `me` argument on the existing tools. Omitted = Main, exactly as today.
- Read an M/E's state (program A, preview B, effect, KEYs) so set-up can be checked before air.
- Safe by default: bad `me` values rejected before anything is sent; responses say when the M/E being
  changed is currently feeding Main program (i.e. the change is live).

- Provision for Vizion AI/R (augmented-reality LiveSet in an M/E, user guide section 16.8): set its C row
  camera and A/B insert sources, run camera calibration, and read AI/R state. See "AI/R" below.

## Non-goals
- Previz (`previz_*` shortcuts), Comps/MEMs, loading LiveSets or switching M/E mode, copy-to-preview
  helpers, multiview/output routing. Possible later.
- Main-only tools stay Main-only: `fade_to_black`, `take_to_black`. Passing `me` to them is rejected.
- Few new tool names (keeps the ~50-tool surface; only `set_me_row` and `ai_calibration` are added; see Approaches).

## Facts this rests on (checked on a Vizion 8-6 and its shortcuts_config; the Mini/TC2 catalogs match)
- Each M/E has the same shortcut family as Main under `v{n}_`: `v{n}_a_row_named_input` (program row A),
  `v{n}_b_row_named_input` (preview row B), `v{n}_background_auto|take|select_fade|select_prev|
  select_index`, `v{n}_dsk{1..4}_take|auto`. Types match Main's.
- M/E count differs per unit: Mini S V1..V4, Vizion and TC2 V1..V8 (from the `switcher` dictionary).
  The user guide says "up to four M/Es (varies by model)", so V5..V8 may not all be M/Es: UNVERIFIED.
- State is in `shortcut_states`: `v{n}_a_row_named_input`, `v{n}_b_row_named_input`, `v{n}_dsk{k}_value`.
  The M/E background effect is the `effect` attribute of the `V{n}` entry in the `switcher` dictionary.
- Per-M/E effect bins exist in `switcher_ui_effects` (`<switcher name="v1">`), with 4 `key` bins each.
- User guide (8-6, ch. 9 and 16): an M/E in **Effect mode** (a LiveSet is its background, e.g. V2 on
  the Vizion) has no A->B transition; Take/Auto are replaced by Position. **Rows can be linked** (colour
  groups): a source change on one row can move linked rows, even Main's.

## AI/R (TriCaster Vizion AI/R, guide 16.8)
What the guide says: AI/R is a LiveSet loaded into an M/E (V2 on the test Vizion has `VizAR.liveset`).
Rows: C = tracking camera (needs PTZ/NDI source, Remove Background on), A and B = inserts, plus the normal
KEYs. Workflow: assign C, calibrate ("Train Camera": pan/zoom through the scene), then place inserts,
then enable Talent in Front. Needs an annual AI/R subscription; more than one AI/R effect is discouraged.

What the HTTP API actually exposes (from this unit's shortcuts_config and live state):
- Row sources: `v{n}_{a|b|c|d}_row_named_input` (V2's C row reads DDR1 live).
- Calibration: `v{n}_c_ai_start_calibration`, `_stop_calibration`, `_reset_calibration`, and the state
  `v{n}_c_ai_calibration_state` (bool, false on V2 now). Same names exist for every V and for previz.
- Layer position/rotation/scale/crop for the A/B inserts: the existing `set_layer_z` / layer targets.
- NOT found in the API: Talent in Front, Remove Background (Setup > AI tab), and any direct T-bar/opacity
  value (only `tbar_pos_reset` and per-row `*_tbar_speed`, which starts an Auto). These look UI-only.
  Unverified: whether delegate shortcuts (`v{n}_delegate`, `_delegate_flags`) reach them.
- Loading the effect itself is `v{n}_set_liveset` (path). Left out of scope (see Open items).

Design for AI/R:
- New tool `set_me_row(me, row a|b|c|d, source)`. switch_program/switch_preview(me) stay as the A/B
  shortcuts. Needed because C/D rows do not fit "program/preview".
- New tool `ai_calibration(me, action start|stop|reset, confirm)`: refuses unless that M/E's effect is an
  AI/R effect (effect path contains "VizAR", case-insensitive; to be confirmed on a second install).
  `reset` throws away the training, so it needs `confirm=true`. `start`/`reset` on an M/E that is feeding
  Main program also need `confirm=true`. Response reads `calibration_state` back and says what to do next
  (train before Talent in Front or inserts).
- `get_switcher_state(me=n)` also shows rows C/D when present, "AI/R effect loaded: yes/no", and the
  calibration state.
- The tool descriptions and README say plainly which AI/R functions are UI-only, so nobody expects them.
- Subscription status cannot be read from the API; an unlicensed unit is only discoverable by the effect
  failing in the UI. Documented, not detected.

## Approaches considered
A. Optional `me` argument on existing tools. CHOSEN (the user agreed). Small surface, no duplicated
   logic, old calls unchanged. Cost: one more argument per tool.
B. Parallel `me_*` tools. Rejected: roughly doubles the tool count, harder for a model to choose, and
   every fix has to be made twice.
C. Free-form `target` string ("main", "v1", "previz"). Rejected for now: exposes internal shortcut
   names, easier to mistype something that goes to air. (`set_layer_z` keeps its `target`.)

## Design
- `me`: integer 1..N, N = number of V inputs reported by the unit. Maps to prefix `v{n}`; Main = `main`.
  Out of range -> ValueError, nothing sent. Shortcut names still pass through the existing catalog check.
- Tools gaining `me`: switch_program, switch_preview, auto_transition, cut_transition,
  set_transition_effect, list_transition_effects, dsk_on, dsk_off, dsk_auto, get_switcher_state.
  Descriptions say "KEY n" for M/Es and "DSK n" for Main.
- Prefix helper replaces the hard-coded `main_` strings in those handlers; with `me` unset the exact
  same shortcut names are sent (regression-tested).
- Effects: `_file_effects` reads the bin for the chosen switcher (`main` or `v{n}`), not always `main`.
- DSK/KEY read-back for M/Es polls `v{n}_dsk{k}_value` from `shortcut_states` (same polling as today);
  Main keeps its current switcher-dictionary read-back, so Main behaviour does not change.
- Row set (program/preview) on an M/E reads the row back and reports it; a mismatch (bad source name, or
  a linked row moved it) is reported as a warning, not hidden. Row links are reported, not changed.
- Effect-mode M/Es (effect path ends in `.liveset`): auto/cut are refused with an explanation (there is
  no A->B transition); row selection is allowed, with a note that it assigns layers.  [my call]
- Live-state note: if the chosen M/E is on Main program (from the tally), the response says so.
- `get_switcher_state(me=n)`: program, preview, effect, mode (mix/effect), and each KEY's on/off.
- README and tool descriptions updated; tests extended with fake M/E responses.

## Verification plan (live, read/restore on a unit's M/Es that are NOT on Main program)
Vizion: V3..V8 (V1 is on program, avoid; V2 is a LiveSet). Mini S: V1..V4 (Main is on Input 1).
Check: row set + read-back (incl. C row); calibration state read-back (start/stop only on a non-air M/E; never reset without the user watching); `v{n}_background_take` is a cut; select_fade then select_prev gives cut;
`select_index` numbering per M/E bin; KEY take/auto/value read-back; Effect-mode behaviour on V2;
whether linked rows propagate. Restore every changed value afterwards. TC2 stays untested unless allowed.

## Left to the builder
Exact response wording, the `me` argument description text, helper names, how much of the tally lookup
to cache, and the fake-device fixtures in tests.

## Open items the user may want to weigh in on
- AI/R: also add loading the AI/R effect onto an M/E (`v{n}_set_liveset`)? It changes the M/E's mode, so
  on a live M/E it would change what is on air. My call for now: not included.
- Effect-mode: refuse auto/cut (my call) vs allow and let the unit decide.
- V5..V8 on the Vizion/TC2: treat all V inputs as M/Es unless live checks show otherwise.

## Verified live (2026-12-03)
Vizion (V3, V5, V8 changed and restored; V1 on Main program and V2 AI/R only read) and Mini S (V4 changed and
restored; Main was on Input 1). TC2 not touched.
- V1..V8 on the Vizion all behave as full M/Es (rows, cut swaps A/B, KEYs). Mini S has V1..V4. The guide's
  "up to four" is per model; the unit's own V list is the truth.
- `v{n}_background_take` is a cut (swaps A and B); `v{n}_background_auto` swaps A/B after the transition.
- Row set + read-back works on A, B and C; KEY take/auto with `_value` read-back works (KEY1, KEY2).
- Fade/cut: `select_fade` is a no-op from a file effect on a Vizion M/E (the design's select_fade + select_prev
  stepping would land on the previous effect). `select_index 0` selects fade from anywhere (Vizion M/E, Mini Main);
  `select_prev` from fade is cut. Code changed to use that.
- M/E effect bins mix `.trans` and `.liveset` slots (V2's slot 3 is `VizAR.liveset`; other M/Es end with
  `4 Layer.liveset`). Selecting a LiveSet slot would switch the M/E into Effect mode, so it is refused and labelled.
- `select_index` numbering matches the M/E's own bin (Flash was preset 3 on V3 and Mini V4).
- `get_switcher_state(me=2)` on the AI/R M/E: mode effect, AI/R loaded, calibration state read (not calibrating).
- Effect-mode refusal (auto/cut) and the "no AI/R effect" refusal verified without sending anything.
- No row-link propagation was observed (no links were configured, so this is untested rather than disproved).
Not verified: `ai_calibration` start/stop/reset on a real AI/R M/E (needs someone watching the Vizion, and
reset must never be sent casually); Talent in Front / Remove Background / insert opacity remain UI-only as far as
the shortcut list shows; TC2 behaviour; effect-slot numbering when a user has customised an M/E's bin.
