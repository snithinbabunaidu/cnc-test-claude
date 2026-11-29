# How to use swissnc (for the machinist)

You need Python 3.11 or newer and this folder. No model key is required for the core: planning,
program generation and verification run on your own computer. A key only adds automatic drawing
reading and a second-opinion critique.

## Install once

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
```

## Start

```bash
python run_server.py
```

Open http://127.0.0.1:8765 in a browser. Nothing leaves your machine unless a model key is set;
with a key, the drawing and the requirements are sent to the model provider.

## Generate a program (no key)

1. Open the Requirements panel and type the part from your drawing. Z0 is the finished front face
   and +Z runs toward the cut-off end (Swiss convention). X values are diameters. Give each feature
   its kind, z start, z end, diameter and tolerance. Click "Load example" to see a filled-in pin.
2. Set material and condition (annealed or hardened matters for cutting data), stock diameter and
   overall length.
3. Choose Generate and start the job.
4. Read the result top to bottom:
   - the verdict badge: **Go · first part** means every blocking check passed within the model;
     **No-go** means a check failed; **Question** means something is unknown or unconfirmed and must be
     answered first. Only a go can be approved. With the shipped, unverified machine profile every
     passing program ends in a question;
   - the Verification tab: one row per check, expandable to findings with block numbers (N...);
   - "declared unfulfilled" features: the planner decided the setup's tool cannot make them (for
     example a shoulder whose diameter drops along +Z needs a grooving or back-turning tool). The
     program leaves that material at the larger diameter for a second operation and says so;
   - the Backplot: blue is the bar as it ends, green lines are feed moves, red dashed are rapids,
     red circles are contacts between a rapid (or the holder) and the bar;
   - the NC tab: copy or download. The program is the HEAD1 machining section only. It must be
     placed inside your shop's proven wrapper (G120, collet, waits, cut-off, pick-off), see
     `templates/star_head1_wrapper.nc`.
5. Before running on the machine: confirm every `verified: false` line in
   `machines/star_sv32jii_fanuc18itb.yaml` (coolant M code, T code format, allowed M codes,
   decimal-point setting, spindle limit, tool spindle direction and wear offset, depth-of-cut limits,
   tool holder lead angle, safe start position) and the material's cutting limits. Only then set
   `verified: true`; the checker is only as right as that file.

## Check what a program read

If a model read the drawing, or the requirements come from a file without your marks, the job stops and
shows each open value beside the drawing:

1. Select a value. On a PDF with text, the screen marks where it is printed.
2. If it is right, press Enter (or Confirm). If not, type the right value, then press Enter.
3. Confirm the material, and tick that nothing on the drawing is missing from the list. To add or remove
   a whole feature, finish or skip, edit the requirements in the form and start again.
4. Enter your name and choose Continue. Anything left open ends the job in a **Question**; so does Skip.

Values you type into the Requirements panel yourself need no confirmation.

## Audit an existing program (no key)

1. Drop the .nc file, choose Audit. Optionally fill the Requirements panel so the finished
   profile and feature coverage can be judged; without it, only dialect, positions, spindle/feed
   and collisions are checked.
2. Start the job and read the checks the same way. Block numbers point at the offending lines.

Command line alternative:

```bash
python -m swissnc.verify path\to\program.nc path\to\manifest.json
```

## With a model key (optional)

Set `ANTHROPIC_API_KEY` in the shell (or copy `.env.example` to `.env`) and restart the server.
Then you can drop a PDF or image of the drawing instead of typing the requirements; the tool
will ask you questions for anything it cannot read with confidence, and a critic reads the
final program independently. The model never writes G-code and never decides release.

Rough cost per generate job with the default model: a few dollars; with `SWISSNC_MODEL=claude-sonnet-5`
well under a dollar. The usage log is shown at the end of each job.

## What a go does not cover

Whether the drawing was read correctly, offset values, insert condition, chatter, deflection of long
thin sections, chip control, surface finish, 3D machine collisions and everything on the sub-spindle
side. Touch off, single-block the first part, measure it.
