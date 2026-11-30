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

Every word on a line the control runs must also be one the interpreter reads, because the control may act
on it. Anything else ends in a question:

- a letter it does not read on that line (Y, C or B for example; R, I or K on a line that is not an arc);
- a second word for one place (a second T, S, F or Z; X together with U; I or K beside R);
- two G codes of one group on one line (G96 with G97, G98 with G99);
- on a G71 or G70 line, anything but that cycle's own words; between its P and Q blocks, anything but
  G00-G03, G40-G42, X/U, Z/W, F, S and arc words (so no T or M codes);
- a block skip `/`: only the run with the skip switch off is checked.

Lines after the program end are not run and are not judged. Not covered: how many M codes this control
accepts on one line (a parameter nobody has confirmed); the check reads all of them.

G71 expansion assumptions (A1-A4):
- A1 passes parallel to Z from the cycle start point, stepping by U each pass (rapid infeed at the start Z).
- A2 each pass feeds until it meets the allowance-offset profile, retracts 45 degrees by R, rapids back.
- A3 a semi-finish pass follows the allowance profile; the approach uses the P block's own G00/G01.
- A4 Type II (pockets) is expanded pocket by pocket with a feed descent along the pocket wall. Whether the
  control has Type II installed is a separate machine-profile fact (`g71_type2_supported`).
- After the cycle, execution resumes after the Q block, as the control does.
- G70 with no F between its P and Q blocks is simulated at the modal F from before the G71 and reported
  as a question: the FANUC manual says the F in the G71 block does not apply to G70, and what this
  control then uses is not confirmed.

M98 and M99 (subprogram call and return) are not modeled and are reported UNSUPPORTED.

G28 (reference return): only the axes the block names move. X/Z give the intermediate point in work
coordinates, U/W give it as a distance from the current position. The named axes rapid to it and on to the
machine reference, and both stretches are collision-checked as rapids. The verifier knows where the
reference is only from the setup record (`reference_position_work_coords`), and labels that as an assumption.
A G28 ends in a question that names the block when:

- the position before it is not known (an audited program that starts with G28, for example), or the setup
  record gives no reference position;
- it names no axis (`G28` alone): what the control then moves is not confirmed;
- X and Z move together on the stretch to the reference and the tool could hit the bar if each axis ran on
  its own. This control keeps that stretch straight only with parameters 1401#1 and 1015#4 both 1, which the
  profile does not record. One axis per block (`G28 U0;` then `G28 W0;`) has only one path.

Programs we generate start from the reference position; foreign programs start from UNKNOWN unless the
caller asserts otherwise.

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
- The program is simulated twice: collisions and depth of cut on the largest bar the stock tolerance
  allows, the finished profile and the playback on the nominal bar.
- Effects not modeled: deflection, chatter, tool wear, thermal growth, offset errors, chip packing, the
  guide bushing as a body (only as a support rule), the sub-spindle, live tools.

## Checks and what they can say

| id | question | can be |
| --- | --- | --- |
| syntax | does every line tokenize | PASS/FAIL |
| number_format | could the control read a length or feed differently (no decimal point, unless the profile confirms calculator input) | PASS/FAIL |
| dialect | is every G and M code modeled and every word on a run line read; behaviour not confirmed on this control; block skip; Star-specific warnings (T format) | PASS/UNKNOWN/UNSUPPORTED |
| allowed_codes | only the M codes that belong in this program section (no collet, C-axis, wait or subprogram codes in the HEAD1 machining section) | PASS/FAIL/UNKNOWN |
| units_modes | G20/G21 before motion and matching the drawing; G18 stated | PASS/FAIL |
| positions | is the start of every move known, and can every G28 path be followed | PASS/UNKNOWN |
| spindle_feed | spindle running, feed and speed present, clamp within the machine maximum, plausible feed magnitudes | PASS/FAIL |
| machine_state | while cutting: spindle direction for the tool, coolant on, the tool's own wear offset applied | PASS/FAIL/UNKNOWN |
| cutting_limits | per cutting move: feed per rev and surface speed inside the material limits, G96 clamped, G99, radial and axial depth held over 0.020 in within the setup limits | PASS/FAIL/UNKNOWN |
| collision | any rapid, or any holder in any move, touching the largest allowed stock, with first-contact coordinates; a G28 return of X and Z that could touch it off the straight line | PASS/UNKNOWN/FAIL |
| bushing_support | is the bar inside the bushing still full diameter while cutting (policy warn/strict) | PASS/WARN/FAIL |
| profile | simulated surface vs the manifest's turned profile, per-feature tolerance; at inside corners only the nose-radius fillet is allowed as excess; shoulder locations probed above the fillet | PASS/WARN/FAIL/UNKNOWN |
| coverage | every manifest feature realized (from the plan, or from the simulation for turned features) | PASS/FAIL/UNKNOWN |
| requirements | assumed or low-confidence dimensions, open questions, unknown material condition | PASS/WARN/FAIL |
| cutting_params | where the G96 clamp engages (information only) | PASS/WARN/UNKNOWN (non-blocking) |
| machine_calibration | is the machine profile, and the material's cutting limits, marked verified | PASS/UNKNOWN |
| drawing_geometry | can the requirements describe one part: no overlapping or missing stretch, nothing in front of Z0, past the overall length or thicker than the bar, no negative tolerance | PASS/FAIL/UNKNOWN |
| drawing_text | for a PDF drawing with text: is each number in the requirements printed on it, and each printed dimension used (see Drawing checks) | PASS/WARN/UNKNOWN |
| dxf_read | for DXF files: could they be read, and does everything shown in them agree with itself (see DXF drawings) | PASS/WARN/UNKNOWN |
| dxf_dimensions | for DXF files: is each number in the requirements stated in them, and each of their dimensions used (see DXF drawings) | PASS/WARN/UNKNOWN |
| dimensions_confirmed | has a person typed or confirmed every dimension, the material, and that nothing is missing (see Confirming dimensions) | PASS/UNKNOWN |

Release = PASS only if every blocking check is PASS or WARN.

## Verdict

| Verdict | When | Approval |
| --- | --- | --- |
| NO-GO | any blocking check FAIL | blocked |
| QUESTION | otherwise, anything UNKNOWN or UNSUPPORTED, including an unverified machine profile or a value nobody has confirmed | blocked until answered |
| GO for a supervised first part | every blocking check PASS or WARN | after human review |

The shipped machine profile is marked unverified, so no program gets a GO until the shop confirms it
and the cutting limits. With AI drawing reading on, a failed or missing AI review also blocks.

Not covered by any verdict yet: an independent second reading of the drawing (there is one person's
confirmation and, for a PDF with text or a DXF, a comparison with its numbers), 3D machine collisions
and the second path, and certification of the simulation against the real machine.

## Confirming dimensions (swissnc/checks/confirmation.py, confirm.py)

A dimension counts when a person typed it, or checked it against the drawing and confirmed it. Values a
model read, taken from a file or a reference program without a person's mark, or assumed stay open, and
the verdict is a question that names them. So do the material and whether anything is missing from the
requirements. A second model call that agrees does not count.

- The datum is not asked for: a Z position of zero without a tolerance, on a face or a stretch of the
  profile.
- In the app, a job with open values stops before planning and shows the drawing beside them. On a PDF
  with its own text it marks where a value or its limits are printed. A person confirms or corrects
  each value, confirms the material and completeness and gives their name, or skips, which ends in a
  question. The program is generated from the corrected values.
- The name, time and changes are kept with the job. A confirmation belongs to the drawing files it was
  made on (PDF, picture or DXF): with a different file attached it no longer counts. Confirmations in a
  model's output are discarded.
- A DXF is not drawn on this screen. Beside each value it lists the DXF dimensions that state it, and
  the person opens the file in a CAD program to check.
- Editing confirmed requirements in the form keeps the confirmations of values left unchanged. Removing
  a feature there asks about completeness again.
- A job run without the confirm step, and `python -m swissnc.verify`, cannot confirm anything.

What it does not do:

- It cannot tell whether the person was right. A confirmed wrong value is believed; on a text PDF the
  drawing check still warns when the number is not printed, and two swapped numbers pass both.
- The name is typed, not a login.
- A requirements file that marks values as typed, or carries a confirmation, is taken as the person's
  own statement.
- It has not been timed with a machinist.

## Drawing checks (swissnc/checks/geometry.py, drawing_text.py)

Both run without a model.

`drawing_geometry` runs whenever there are requirements. A contradiction fails; a missing stretch or
diameter is a question. It looks only at the outer turned profile (cylinders, necks, flanges, tapers,
chamfers).

`drawing_text` runs in a job when a PDF drawing has text. In the drawing's units it compares:

- each cylinder diameter and its limits, and the end diameters of tapers and chamfers;
- each position along Z with sums of the printed lengths (one end of a chamfer may follow from its size);
- the stock diameter and limits (when read from the drawing), the material and the units;
- the other way round: every printed diameter, length and chamfer must be used.

A mismatch on a value a program read is a question. A value a person typed or confirmed is only warned
about.
The reference program in a job is judged with the same drawing checks.

What it does not do:

- It cannot tell which feature a number belongs to, so two swapped diameters pass.
- It does not compare length tolerances, radius or angle callouts, fit classes, surface finish or
  geometric tolerances.
- A position found by subtraction (dimensioned from the back of the part) raises a question, and
  callouts it does not understand, such as threads, can raise unnecessary ones.
- It does not run on images, on scanned pages (a page mostly covered by a picture is ignored even if
  it has recognized text) or on text drawn as lines. Those values rest on the person who confirms them.

It has been measured on generated drawings only (`BENCHMARK.md`).

## DXF drawings (swissnc/dxf/, checks/dxf_dimensions.py)

Runs without a model, with no library beyond what the app already uses. A DXF is only read for its
numbers and text: the file is never sent to a model, and a DXF alone cannot make the requirements.

**What is read**

- Text (ASCII) DXF files. Dimensions of these kinds: linear, aligned, diameter, radius, angle and
  ordinate, in model space, on layouts and inside inserted blocks.
- A dimension's value and tolerance are taken from the text drawn for it: equal or unequal plus and
  minus, stacked tolerances and limits. Counts ("2X"), "TYP", "THRU", reference and basic marks, a
  second unit in brackets and chamfer notes such as ".020 X 45°" are understood.
- Other visible text: notes, title block fields, leader notes and tables. When the file has dimension
  objects, only text that looks like a dimension (Ø, ±, R, "X 45", stock, tolerance notes) is read for
  numbers; when it has none (exploded), all text is read as for a PDF.
- A general tolerance note in text (such as `.XXX ±.005`) applies, in the same file, to diameters,
  lengths and chamfers that state no tolerance of their own.
- Units, inches or millimetres, only when the file's units setting, its text, unit marks and any unit
  conversion in a dimension style all agree. A file that says nothing has unknown units: its numbers are
  compared as written and nothing is filled in.

**What becomes a question** (`dxf_read`)

- The file cannot be read (binary DXF, DWG, cut off, damaged).
- A dimension's text disagrees with the geometry it measures (a number typed over the drawing is held to
  the precision of its style), with the text typed for it, with the saved measurement or with the
  tolerance set in its style.
- A dimension is not understood (words, fractions, threads, MAX or MIN, unknown symbols, text in
  several pieces) or has no drawn text, so its value was worked out from the geometry.
- Units missing or contradictory, or different from the requirements' (then no numbers are compared).
- Content that is there but not read: geometric tolerance frames, arc length and jogged radius
  dimensions, pictures, underlays, embedded objects, objects made by another program, references to
  other files.

**What is compared** (`dxf_dimensions`): everything the PDF text check compares, and every diameter,
length and chamfer in the DXF must be used. Radius and angle dimensions are compared too (an angle also
counts as used when a taper or chamfer in the requirements makes it, within half a degree). The stock
size and material are only compared when the DXF states them.

As with the PDF check, a mismatch on a value is a question if a program read that value and a warning if
a person typed or confirmed it. The other items above are questions while any value is still
program-read and warnings once a person has typed or confirmed them all; the confirm screen shows them.
A file that cannot be read is always a question.

**What is filled in**, before the confirm step, only where the file's units match the requirements':

- a missing tolerance (+0/-0) of a diameter, radius or angle, when a dimension object states it, every
  other statement of that number agrees, and no unread or doubtful item shows the number;
- a missing stock diameter or tolerance, from a line that states the bar (`STOCK: Ø.375 BAR`).

A value filled in is marked as taken from CAD and stays open until a person confirms it. Values a person
typed or confirmed are never changed. Positions, lengths and the material are never filled in.

**What it does not do**

- It does not interpret the part's geometry, so it cannot tell which feature a number belongs to: two
  swapped diameters pass, and nothing is read about Z0 or which end is the front.
- It does not compare length tolerances, surface finish, threads, fits or geometric tolerances.
- Dimensions on layers that are off, frozen or not printed are not read (noted, not asked about).
- Positions are checked as sums of the dimensioned lengths, ordinate values included, so a wrong number
  that happens to be such a sum passes.
- It has only been tried on files generated for its tests. No DXF from a shop or from a CAD program has
  been tried, so expect questions on real files that these tests do not show.

## Fault tests (tests/)

`test_fault_injection.py` plants known faults one at a time in a passing program, judged against a
profile marked verified; each must not be approved. They cover wrong shape, motion into the bar,
cutting conditions, spindle, coolant and offsets, machine codes, a missing decimal point, words the check
does not read and reference returns (G28). A misread value a program read must end in a question; the same
value confirmed by a person is listed as an expected failure, since nothing else has read the drawing.
`test_unread_words.py` covers unread words on ordinary and cycle lines, `test_drawing_checks.py` the drawing checks,
`test_dxf.py` the DXF reading, checks and filling on generated files with planted mistakes,
`test_confirm.py` the confirm step and `test_machine_rules.py` the machine rules. Add every newly found
miss to the fault list.

Planned: diameter read as radius, Z reversed, changed holder, per-axis rapid model.

## What a GO means

"Within this model, with these setup assumptions, this exact program text (sha256 in the report) produces the
manifest's turned profile without any modeled contact, in an allowed machine state and inside the recorded
cutting limits." Every dimension in that manifest was typed or confirmed by a person. It does not say that the
person was right beyond the drawing checks above, and it is not a substitute for touching off the tools and
measuring the first part.
