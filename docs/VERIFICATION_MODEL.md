# Verification model

This document is the honest boundary of what "verified" means in this repository.

## Coordinate model

- Programmed X is a diameter; the simulator works in radius.
- Z0 is the finished front face. +Z goes into the bar toward the guide bushing (Star G120 Z0 convention).
- The raw bar protrudes `stock_front_z` in front of Z0 before facing (setup record, default 0.030 in).
- The bar is modeled as an ideal cylinder of the nominal stock diameter from `stock_front_z` to
  `modeled_bar_length`. Stock tolerance is recorded but not yet swept as a worst case (planned mutation).

## Interpreter (swissnc/nc/interpreter.py)

Modeled: G00 G01 G02 G03 G04 G18 G20 G21 G28 G40 G41 G42 G50(S) G70 G71 G80 G96 G97 G98 G99, X/Z/U/W words,
T words (FANUC and Star gang formats), M codes from the machine profile (Star SV table), F, S.

Not modeled (reported UNSUPPORTED, blocks release): G32/G92 threading, G72-G76 cycles, G90/G94 single cycles,
G54-G59, macros/variables, subprograms M98, G50 X/Z coordinate presets, any M code absent from the profile.

G71 expansion assumptions (A1-A4):
- A1 passes parallel to Z from the cycle start point, stepping by U each pass (rapid infeed at the start Z).
- A2 each pass feeds until it meets the allowance-offset profile, retracts 45 degrees by R, rapids back.
- A3 a semi-finish pass follows the allowance profile; the approach uses the P block's own G00/G01.
- A4 Type II (pockets) is expanded pocket by pocket with a feed descent along the pocket wall. Whether the
  control has Type II installed is a separate machine-profile fact (`g71_type2_supported`).
- After the cycle, execution resumes after the Q block, as the control does.

G28: the path goes to the intermediate point then to machine reference. The verifier can only place the tool
afterwards if the setup record gives the reference position in work coordinates (`reference_position_work_coords`),
and it labels that as an assumption. Programs we generate start from that position; foreign programs start
from UNKNOWN unless the caller asserts otherwise.

Rapid interpolation: straight-line. FANUC parameter 1401#1 (LRP) decides linear vs per-axis motion on the real
control. A per-axis model is a planned addition; until then a rapid that is clear in a straight line but not
per axis would be missed. This is listed in the report assumptions.

## Simulator (swissnc/sim/turning2d.py)

- Tools are convex polygons relative to the programmed (imaginary tip) point: an insert (35 degree wedge,
  93 degree lead by default, nose arc tangent to the tip's Z and X lines, i.e. FANUC imaginary nose #3 geometry)
  and a holder box. Both come from the setup record.
- A feed move removes everything the insert sweeps (convex hull of the insert at both ends of each segment);
  the holder must not touch stock. A rapid move must touch nothing. Contact tolerance 0.0002 in.
- Material that becomes disconnected from the bar (facing slug, parted piece) is removed from the model.
- Arcs are chorded (24 segments).
- Effects not modeled: deflection, chatter, tool wear, thermal growth, offset errors, chip packing, the
  guide bushing as a body (only as a support rule), the sub-spindle, live tools.

## Checks and what they can say

| id | question | can be |
| --- | --- | --- |
| syntax | does every line tokenize | PASS/FAIL |
| dialect | is every G and M code modeled and permitted on this control; Star-specific warnings (M08 = C-axis, T format) | PASS/UNSUPPORTED |
| units_modes | G20/G21 before motion and matching the drawing; G18 stated | PASS/FAIL |
| positions | is the start of every move known | PASS/UNKNOWN |
| spindle_feed | spindle running, feed and speed present, G50 clamp with G96, plausible feed magnitudes | PASS/FAIL |
| collision | any rapid, or any holder in any move, touching modeled stock, with first-contact coordinates | PASS/FAIL |
| bushing_support | is the bar inside the bushing still full diameter while cutting (policy warn/strict) | PASS/WARN/FAIL |
| profile | simulated surface vs the manifest's turned profile, per-feature tolerance, inside-corner fillet zone excluded, shoulder locations probed above the fillet | PASS/WARN/FAIL/UNKNOWN |
| coverage | every manifest feature realized (from the plan, or from the simulation for turned features) | PASS/FAIL/UNKNOWN |
| requirements | assumed or low-confidence dimensions, open questions, unknown material condition | PASS/WARN/FAIL |
| cutting_params | SFM/feed inside the qualified envelope for the material condition (advisory until the shop supplies data) | PASS/WARN/UNKNOWN (non-blocking) |

Release = PASS only if every blocking check is PASS or WARN. The critic agent's opinion is shown, never used.

## Mutation tests (tests/)

Implemented today: units swapped G20->G21 (blocked), rapid into stock (caught with block number),
unmodeled G92 (UNSUPPORTED blocks), the supplied O3201 program (FAIL with N0100 named).

Planned: diameter read as radius, Z reversed, missing shoulder, changed offset/holder, stock at maximum
diameter, NC edited after verification (hash mismatch), per-axis rapid model.

## What a PASS means

"Within this model, with these setup assumptions, this exact program text (sha256 in the report) produces the
manifest's turned profile without any modeled contact." It is the evidence a programmer would otherwise gather
by dry-running and single-blocking. It is not a substitute for touching off the tools and measuring the first part.
