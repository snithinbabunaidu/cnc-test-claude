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
     `templates/star_head1_wrapper.nc`;
   - the setup sheet: what to set at the machine for this program, see [Setup sheet](#setup-sheet).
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

## Add a DXF drawing (optional)

Drop the `.dxf` in with the other files. SwissNC reads its dimensions, but not which part of your pin
each one belongs to, so a DXF alone is not enough: type the requirements in the panel, or (with local AI)
add a PDF or picture of the drawing. Attach the PDF print too if you have it, because SwissNC does not
draw DXF files.

What it does with the DXF:

1. **Compares** your requirements with the DXF's dimensions. A number that is not in the DXF, or a DXF
   dimension nothing uses, is a **Question** if a program read your values and a warning if you typed
   them.
2. **Fills in** only what cannot be mixed up: a missing tolerance on a diameter, radius or angle, and the
   bar size from a note such as `STOCK: Ø.375 BAR`. It never changes a value you typed, and never fills
   in lengths, Z positions or material. What it adds shows as "taken from CAD" and you must confirm it.
3. **Tells you** what it could not read or does not trust, for example a number typed over geometry of a
   different size. Open the DXF in your CAD program and look at those first.

For a clean reading, save it as a text (ASCII) DXF, 2007 or later if you can, with the drawing units set
to inches or millimetres, and with dimensions left as dimensions (not exploded).

What it reads: linear, aligned, diameter, radius, angle and ordinate dimensions with their tolerances
(also stacked and limit styles); notes, title block fields and leader notes that state a size; a general
tolerance note such as `.XXX ±.005`.

What it does **not** read: the shape of the part; geometric tolerances, surface finish, threads and fit
classes; arc length and jogged radius dimensions; pictures, embedded objects and other referenced files;
anything on a layer that is switched off or not printed. Binary DXF and DWG files cannot be read at all.
The full rules are in `VERIFICATION_MODEL.md`.

So far this has only been tried on test files made for it, not on a DXF from your shop. Treat your first
real files as a trial, and report anything it gets wrong or cannot read.

## Audit an existing program (no key)

1. Drop the .nc file, choose Audit. Optionally fill the Requirements panel so the finished
   profile and feature coverage can be judged; without it, only dialect, positions, spindle/feed
   and collisions are checked.
2. Start the job and read the checks the same way. Block numbers point at the offending lines.

An audit asks a question about every word SwissNC does not read on a line the machine runs (for example
a second T word on one line, a Y move, or an M code on a G70 line), and about every block skip `/`,
because it only checks the run with the skip switch off. The full list is in `VERIFICATION_MODEL.md`.

Command line alternative:

```bash
python -m swissnc.verify path\to\program.nc path\to\manifest.json
```

## Setup sheet

Every job that generated or audited a program has a printable sheet of what to set at the machine.

**Open or save it.** Open the job, go to **Review & export**, and choose **Open setup sheet** or **Save
setup sheet**. Print the opened page with Ctrl+P. A job that failed after it had a program offers the
sheet beside the error. A copy made when the job ended is also kept with the job and in the diagnostic
bundle (`artifacts/setup_sheet.html`). That copy never shows a later approval; the sheet from the app
does.

**What is on it:**

- on top, whether the program may be run (go and approved, question, no-go or not checked), with the
  open questions and the reasons;
- program number and SHA-256 checksum; part name, drawing number and revision;
- material, bar diameter, and how far the bar sticks out before facing;
- guide bushing and collet;
- every tool the program calls: station, wear offset, the setup record's tool, and where the program
  differs from that record. A T word the check did not read (a second one on a line, one on a cycle
  line or after the program end) is listed as a warning. On a line the machine runs it also makes the
  verdict a question;
- work zero, and the position the check assumed the axes start from;
- what the check does not cover, and boxes to sign.

**How to read it:**

- Values come only from the job and the machine profile saved with it. **Not recorded** and **unknown**
  mean neither of them says it: find out at the machine, do not assume. **Unverified** means the value
  is from the machine profile and nobody has confirmed it on the machine.
- Offset values (touch-off and wear) are not on the sheet. Measure them.
- Check that the file you load is the one on the sheet. The `.nc` the app exports has the sheet's
  checksum; an audit also lists the checksum of the file as you uploaded it. In PowerShell (capital or
  small letters mean the same):

  ```powershell
  Get-FileHash .\program.nc -Algorithm SHA256
  ```

  The program copies inside the diagnostic bundle are drafts saved with Windows line endings, so their
  checksum differs: do not load those. A match says nothing about what is in the control's memory.
- To fill in what is "not recorded", add it to the setup in the machine profile: `collet_size:` and
  `guide_bushing_size:` for the setup, `insert_part_number:` and `holder_part_number:` for a tool. Any
  other field with `collet` or `bushing` in its name, and any other field of a tool, is printed too. Then
  run a new job: a sheet always uses the profile saved with its job.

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
