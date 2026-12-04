# Vizion AI/R walkthrough (tested live)

Tested 2026-12-03 on a TriCaster Vizion (8-6), M/E 2 (`V2`), with two PTZ cameras
(Input1, Input2) and a green-screen clip on DDR1. Use this to walk someone through it again.

## What AI/R is (per the 8-6 User Guide, section 16.8)

One M/E carries the AI/R LiveSet. It has three source rows:

- **C row** - the camera. It provides the talent, the real scene behind them, and the
  motion tracking. It is *not* a separate talent / foreground / background trio.
- **A and B rows** - insert layers (graphics, clips, people, virtual sets). With Talent in
  Front on, the talent can appear in front of or behind each insert.

Needs an active Vizion AI/R subscription. Use only one AI/R effect at a time.

## What the MCP does and what you do in the UI

| Step | Who |
| --- | --- |
| Check AI/R is loaded on the M/E (`get_switcher_state` with `me`) | MCP |
| Put the camera on C, inserts on A/B (`set_me_row`) | MCP |
| Start / stop training, read calibrating state (`ai_calibration`) | MCP |
| Remove Background (Setup panel, AI tab: target, feature, Active) | **UI only** |
| Move the camera (PTZ controls) | **UI only** |
| ABC T-bar (insert opacity / visibility) and A/B delegate buttons | **UI only** |
| Talent in Front | **UI only** |

`ai_calibration reset` throws away the training. It needs `confirm: true`. Never use it casually.

## Recipe

1. `use_tricaster` to the Vizion. `get_switcher_state me=2` should say
   `AI/R effect loaded: yes`. If not, load the VizAR LiveSet on that M/E in the UI
   (V2 slot 3 on this unit).
2. `get_tally` and `get_record_state` / `get_stream_state`. If the M/E is on Main program,
   the changes are live. Confirm nothing is recording or streaming first.
3. `set_me_row me=2 row=c source=<camera>`.
4. UI: Setup panel > AI tab > target = the camera, feature = Remove Background.
   Only turn it on when a person is in front of the camera (see Gotchas).
5. UI: frame the camera with its PTZ controls. Make sure no inserts are visible and
   Talent in Front is off.
6. `ai_calibration me=2 action=start`. Expect "Confirmed: calibrating."
7. UI: move the *same* camera that is on C: pan left to right, tilt top to bottom,
   zoom wide to tight. Slowly, once or twice, about 30-60 seconds, scene still.
8. `ai_calibration me=2 action=stop`. Expect "Confirmed: not calibrating."
   There is no "done" signal. Coverage is the only measure.
9. `set_me_row me=2 row=a source=<insert>`.
10. UI: select the A delegate under the **ABC T-bar** and pull the ABC T-bar until the insert appears.
11. Test: move the camera a little. If the insert stays put in the scene (moves with the
    picture), tracking works. If it stays fixed on screen or jitters, retrain with more coverage.

## Gotchas we hit

- **Trained the wrong camera.** The camera moved in the UI must be the one on C. We first
  trained while moving Input2 with Input1 on C; the run saw a static camera and was wasted.
- **Black picture with working VU meters.** Remove Background removes everything that is
  not a person. On an empty studio it erases the whole picture. Untick Active to confirm.
- **Insert invisible.** The ABC T-bar hides it. The API shortcut `v2_background_goto_top`
  does *not* move it (the `v2_background_value` state stayed 0). Do it in the UI.
- **Two T-bars.** One belongs to the A/B/C strips (insert opacity); the other belongs to the
  PGM and PREV strips (transitions). Use the ABC one.
- **Web UI cannot show M/E monitors.** LivePanel Web shows a test pattern with
  "set Output 4 to Web Follow". The Main Program monitor in LivePanel Web does work.
- **M/E on Main program means live.** The tool says so. Someone had taken V2 to program
  mid-test; check `get_tally` before and after.
- **Remove Background only targets inputs.** The AI tab's Target menu lists Input 1-44, not
  DDRs or buffers, so a media-player clip cannot be the segmented talent without looping it
  back in as an input (untried).
- **DDR1 clip.** `ddr_timecode` shows whether it is playing (elapsed time changes / loops).

## Layer values

For A/B layers: `v2_a_position_*` (0 = centre), `v2_a_rotation_*` (degrees),
`v2_a_scale_*` (state 1.0 = full size; shortcut 100 = full size).
Before changing them, read `shortcut_states` and note the originals. This unit's A layer was
at x -8.23, y 4.43, rotation x 9.33 / y -157.33, scale 0.283 before we reset it.

## Not yet tested

- Talent in Front (needs a person in front of the C camera, or a segmented DDR clip on C).
- Remove Background on a real person.
- The B-row insert.
- Whether `ai_calibration start` adds to or replaces earlier training.
