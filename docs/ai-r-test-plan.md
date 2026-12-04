# Vizion AI/R test plan (with a talent)

A step-by-step test for a session with a second person. About 30 minutes.
Background and gotchas: [ai-r-walkthrough.md](ai-r-walkthrough.md).

## Roles

- **Talent** - stands in front of the camera on the C row (Input2 on the tested unit).
- **Operator** - runs the Vizion's UI (Setup panel, PTZ controls, T-bars, buttons) and
  watches the M/E PGM and PREV monitors.
- **Claude (MCP)** - does the API steps and reads back state. It cannot see the picture,
  so the operator describes what they see.

## Before the talent arrives

1. Say "start AI/R test". Claude selects the Vizion, checks the AI/R (VizAR) effect is loaded
   on the M/E (V2 on the tested unit), checks nothing is recording or streaming, and says where
   Main program is. Claude can put Main back on V1 if wanted.
2. Check the camera for C and DDR1 are working.
3. In the Setup panel's AI tab, make sure Remove Background is **off**. Training happens with it off.

## Part 1 - Train the camera (talent out of frame)

Talent out of frame is a judgment call; the guide does not say. An empty, still scene gives
cleaner training.

1. Claude sets the C row to the camera and checks it.
2. Operator frames the shot with the camera's PTZ controls.
3. Operator hides the inserts by pulling the **ABC T-bar** to where they disappear, and makes
   sure **Talent in Front is off**.
4. Claude starts training (`ai_calibration start`) and confirms "calibrating".
5. Operator moves the same camera slowly: pan left to right, tilt top to bottom, zoom wide to
   tight. Once or twice, 30-60 seconds, scene still.
6. Operator says "stop". Claude stops training and confirms "not calibrating".

## Part 2 - Prove tracking

1. Claude puts an insert (for example DDR1) on A.
2. Operator pulls the ABC T-bar until it appears.
3. Operator pans or zooms the camera slightly.

Pass: the insert stays put in the scene and moves with the picture.

## Part 3 - Remove Background with a real person

1. Talent stands in frame in front of the backdrop, roughly 6-10 feet from the camera.
2. Operator: AI tab, target = the C camera, feature = Remove Background, tick Active.
3. Operator looks at the PGM monitor.

Pass: the talent shows alone, background removed.
Fail: black picture or bad edges - describe it. (Black with nobody in frame is expected.)

## Part 4 - Talent in Front

1. Claude puts the insert on A; operator shows it with the ABC T-bar.
2. Operator positions the insert so the talent can overlap it. Claude can move it with the
   layer position shortcuts if told left, right, up or down.
3. Operator turns on **Talent in Front** (button below the ABC T-bar).
4. Talent steps in front of the insert's area.
5. Compare Talent in Front on and off.

Pass: with it on, the talent appears in front of the insert.

## Part 5 - Second insert, tracking with talent

1. Claude puts a second source on B; operator selects B under the T-bar.
2. Operator moves the camera slightly with the talent present.

Pass: both inserts stay anchored and the talent stays in front.

## Wrap-up

1. Claude reads back the final state: rows C, A, B and calibration.
2. Claude records passes and failures in `docs/ai-r-walkthrough.md`, then commits and pushes.
3. Operator puts Main program back where they want it.

## If something goes wrong

- **Black picture:** untick Remove Background; check someone is in frame.
- **Insert invisible:** use the T-bar beside the A/B/C strips, not the PGM/PREV one.
- **Insert slides or stays fixed:** retrain with wider coverage, and move the same camera that
  is on C.
- **Bad training:** do not use `ai_calibration reset` casually; it throws the training away
  and needs `confirm`. Ask first.

## Result log

| Part | Result | Notes |
| --- | --- | --- |
| 1 Train | | |
| 2 Tracking | | |
| 3 Remove Background | | |
| 4 Talent in Front | | |
| 5 Second insert | | |
