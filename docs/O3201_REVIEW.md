# Review of the supplied program O3201

Verdict: **blocked**. Not because a model dislikes it, but because the simulator, given the program's own
stated conventions, shows the tool inside the bar on rapid moves. The full machine-generated report is in
`examples/o3201_friend.verification.md`; run it yourself with

```bash
python -m swissnc.verify examples/o3201_friend.nc examples/o3201_manifest.json
```

The manifest used here was reverse-engineered from the program's own profile (there is no drawing yet), so the
profile findings only show what the program does relative to what it *says* it does.

## The core defect: two different meanings of +Z in one program

The program declares Z0 at the front face and +Z into the part, which is the correct Swiss convention. The
profile (N0130-N0250) follows it. The approach and retract moves do not:

- N0070 `G00 X0.390 Z0.050` puts the tool 0.050 *behind* the face, inside the bar's length, at a clear diameter.
  Fine on its own.
- N0100 `G00 X0.390 Z0.050` after facing to center at Z0 moves outward *and* 0.050 into the bar at rapid.
  The simulator's first contact is at Z0.0002, penetration 0.041 in. On a conventional lathe this move would be
  an air move, which is presumably where it came from.
- The G71 cycle starts at that same point. G71 infeeds at rapid at the cycle-start Z; with Z0.050 inside the
  bar, every roughing level plunges into solid stock (N0120 findings, penetration 0.009-0.015 in per level).
- N0270 `G00 X0.390 Z5.450` retracts *deeper* into the bar at the end of the finish pass.

Each clearance move should be at negative Z (in front of the face) or a pure X move. The program's author
treated +Z as "away from the part" for clearance and "into the part" for geometry. Both cannot be true.

## Controller and machine dialect

- `M08`/`M09`: on Star SV machines these are C-axis ON/OFF; coolant is `M25`/`M26` (Star SV-20 manual, applied
  to the SV-32JII: needs confirmation on the machine). If the machine agrees with the SV-20 table, this program
  runs dry and engages the C-axis.
- `T0101`: Star gang tools are called as `T100`..`T900` with wear offsets `T01`..`T09` in a motion block.
  `T0101` is FANUC textbook form. What the control does with it here is unknown.
- `G28 U0 W0` at the start and end: reference return through the current position; fine in principle, but
  on a two-path Star program this section would live inside a HEAD1 wrapper with `G120`, collet and wait
  codes. The program is a fragment, not a runnable Star program.
- `G71` with a Type II profile (first P block has X and Z; diameter reverses at the neck and flange): legal on
  16i/18i if the Type II option is present. Unknown here.
- `G96 S150` with `G50 S5000`: 150 SFM at 0.199 in needs 2,880 rpm, so the clamp never engages on the shaft;
  at the 0.121 land it needs 4,700 rpm. The spindle limit on this machine is 7,000 rpm per the spec sheet.
  Whether 150 SFM is right for the bar's actual condition (annealed vs hardened 440C) is unknown.

## What the tool cannot make

Two shoulders have the diameter *decreasing* along +Z: the neck start at Z4.300 (0.199 to 0.157) and the
back of the flange at Z5.130 (0.250 to 0.235). Their walls face +Z. A right-hand OD tool feeding toward +Z has
its body on the -Z side, so plunging down those walls puts the insert's end edge into the shaft. The
simulation shows the resulting taper (F4 gouged 0.005 in on diameter near Z4.29, F7 likewise at Z5.13). Those
features need a grooving or back-turning tool. No amount of program editing fixes this with T1 alone.

The 0.036 chamfer programmed with G40 and the nose radius in a comment comes out 0.009 in big on diameter at
the face (the classic uncompensated-chamfer error); the verifier computes it from the swept insert.

## What is missing entirely

Cut-off, any second-path work, the transverse holes and the knurl called out in the original request, the
after-knurl blank calculation. The program covers the OD only, and says so in comments.

## Whether it would produce the part

No. As written it crashes at N0100. With the clearance Z signs fixed it would still leave the +Z-facing
shoulders tapered, the chamfer oversize, and the neck/flange shoulder positions off by the nose radius fillet.
With the setup's coolant and T-code conventions unverified it might also run dry.

## What the CTO's program would let us do

Run the same verifier on it, side by side. The comparison is behavioral (what material each program removes,
where each program's tool goes), not textual. See `docs/QUESTIONS_FOR_THE_SHOP.md` for the inputs needed.
