# Verification report

Release: **FAIL**

- collision: FAIL - 8 colliding move(s)
- profile: FAIL - max radial deviation 0.0210 in; 8 feature(s) out of tolerance
- coverage: FAIL - 0/9 features covered

| Check | Status | Summary |
| --- | --- | --- |
| Tokenization and program structure | PASS | 40 lines, 0 issue(s) |
| Controller dialect coverage | PASS | all codes modeled |
| Units, plane and modal start state | PASS | consistent |
| Position knowledge along the program | PASS | all move start points known |
| Spindle and feed state during cutting | PASS | consistent |
| Rapid moves and tool body versus stock | FAIL | 8 colliding move(s) |
| Guide bushing support during cutting | WARN | 11 cut(s) with pre-machined bar in the bushing (policy: warn) |
| Finished profile versus requirements | FAIL | max radial deviation 0.0210 in; 8 feature(s) out of tolerance |
| Feature coverage | FAIL | 0/9 features covered |
| Requirements completeness | WARN | 9 features, 28 caveat(s) |
| Cutting parameters versus qualified envelope | UNKNOWN | no envelope on file |

## Controller dialect coverage (PASS)
- [warning] N0030: T0101 -> gang station 1, offset 01 (4-digit T with station < 10 is FANUC style, not Star gang T100..T900: verify)
- [warning] N0060: WARNING M8: M08 is C-axis ON on Star SV; coolant is M25
- [warning] N0280: WARNING M9: M09 is C-axis OFF on Star SV; coolant off is M26
  - assumptions: G-code system: A

## Units, plane and modal start state (PASS)
- [warning] -: G18 (ZX plane) not stated; arcs would rely on the default
  - assumptions: diameter programming (X = diameter) per machine profile

## Position knowledge along the program (PASS)
- [warning] N0020: reference return path depends on current position and machine reference; verify clearance on the machine
- [warning] N0300: reference return path depends on current position and machine reference; verify clearance on the machine

## Rapid moves and tool body versus stock (FAIL)
- [error] N0100: rapid move contacts stock with the insert: penetration 0.0413 in, first contact at Z0.0002 X0.0017 (dia); move from X0.0000 Z0.0000 to X0.3900 Z0.0500
- [error] N0120: rapid move contacts stock with the insert: penetration 0.0090 in, first contact at Z0.0500 X0.3746 (dia); move from X0.3900 Z0.0500 to X0.3500 Z0.0500
- [error] N0120: rapid move contacts stock with the insert: penetration 0.0121 in, first contact at Z0.0500 X0.3490 (dia); move from X0.3900 Z0.0500 to X0.3100 Z0.0500
- [error] N0120: rapid move contacts stock with the insert: penetration 0.0118 in, first contact at Z0.0500 X0.3088 (dia); move from X0.3900 Z0.0500 to X0.2700 Z0.0500
- [error] N0120: rapid move contacts stock with the insert: penetration 0.0121 in, first contact at Z0.0500 X0.2687 (dia); move from X0.3900 Z0.0500 to X0.2300 Z0.0500
- [error] N0120: rapid move contacts stock with the insert: penetration 0.0292 in, first contact at Z0.0299 X0.2807 (dia); move from X0.3900 Z0.0500 to X0.1230 Z0.0010
- [error] N0120: rapid move contacts stock with the insert: penetration 0.0007 in, first contact at Z5.4010 X0.3900 (dia); move from X0.2370 Z5.4010 to X0.3900 Z5.4010
- [error] N0260: rapid move contacts stock with the insert: penetration 0.0032 in, first contact at Z0.0500 X0.3900 (dia); move from X0.2350 Z5.4000 to X0.3900 Z0.0500
  - assumptions: straight-line interpolation of rapids (non-linear rapid also checked when profile sets rapid_mode); contact tolerance 0.0002 in; tool envelopes from the setup record; stock as an ideal cylinder of nominal diameter

## Guide bushing support during cutting (WARN)
- [warning] N0120: cutting at Z4.651 while the bar inside the guide bushing (Z > 4.751) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0120: cutting at Z4.302 while the bar inside the guide bushing (Z > 4.402) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0120: cutting at Z4.651 while the bar inside the guide bushing (Z > 4.751) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0120: cutting at Z0.037 while the bar inside the guide bushing (Z > 0.137) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0150: cutting at Z0.170 while the bar inside the guide bushing (Z > 0.270) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0170: cutting at Z4.300 while the bar inside the guide bushing (Z > 4.400) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0180: cutting at Z4.300 while the bar inside the guide bushing (Z > 4.400) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0190: cutting at Z4.650 while the bar inside the guide bushing (Z > 4.750) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0210: cutting at Z5.105 while the bar inside the guide bushing (Z > 5.205) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0230: cutting at Z5.130 while the bar inside the guide bushing (Z > 5.230) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0240: cutting at Z5.130 while the bar inside the guide bushing (Z > 5.230) has already been machined below stock diameter: unsupported cut, chatter and size error risk
  - assumptions: tool-to-bushing gap 0.1 in from the setup record; bushing sized to nominal stock diameter; policy 'warn': strict fails release, warn reports only (bushing_support_policy in the machine profile)

## Finished profile versus requirements (FAIL)
- [error] -: feature F2 at Z0.000: excess material (undercut) 0.0094 in on diameter (target dia 0.1210, simulated 0.1304, tol +/-0.0010)
- [error] -: feature F4 at Z4.274: gouge (undersize) 0.0059 in on diameter (target dia 0.1990, simulated 0.1931, tol +/-0.0010)
- [error] -: feature F7 at Z5.114: gouge (undersize) 0.0045 in on diameter (target dia 0.2500, simulated 0.2455, tol +/-0.0010)
- [error] -: feature F8 at Z5.396: excess material (undercut) 0.0022 in on diameter (target dia 0.2350, simulated 0.2372, tol +/-0.0010)
- [warning] -: step at Z0.170 is only 0.0060 in on diameter: with this nose radius it is a blend, simulated mid-point at Z0.1666 (-0.0034 in)
- [error] -: shoulder at Z4.300 (dia 0.1570 to 0.1990) not found in the simulated surface within +/-0.010
- [warning] -: step at Z5.105 is only 0.0150 in on diameter: with this nose radius it is a blend, simulated mid-point at Z5.1040 (-0.0010 in)
- [error] -: shoulder at Z5.130 (dia 0.2350 to 0.2500) not found in the simulated surface within +/-0.010
- [info] -: inside corners carry a fillet of about the nose radius (0.010 in zone excluded); if the drawing requires sharper inside corners a different tool is needed
  - assumptions: ideal tool geometry from setup; no deflection, wear or offset error; nose radius modeled in the swept insert (G40 imaginary tip convention); inside-corner exclusion zone 0.010 in

## Feature coverage (FAIL)
- [error] -: feature F1 (face: front face) has no operation in this program
- [error] -: feature F2 (chamfer: front chamfer to dia .193) has no operation in this program
- [error] -: feature F3 (od_cylinder: dia .193 land) has no operation in this program
- [error] -: feature F4 (od_cylinder: dia .199 main shaft) has no operation in this program
- [error] -: feature F5 (neck: dia .157 neck) has no operation in this program
- [error] -: feature F6 (od_cylinder: dia .235 body) has no operation in this program
- [error] -: feature F7 (flange: dia .250 flange) has no operation in this program
- [error] -: feature F8 (od_cylinder: dia .235 tail) has no operation in this program
- [error] -: feature F9 (cutoff: part off at 5.400) has no operation in this program

## Requirements completeness (WARN)
- [warning] -: F1.z_start = 0.0 low confidence 0.60
- [warning] -: F1.z_end = 0.0 low confidence 0.60
- [warning] -: F2.z_start = 0.0 low confidence 0.60
- [warning] -: F2.z_end = 0.036 low confidence 0.60
- [warning] -: F2.diameter = 0.121 is ASSUMED (assumed land per program comment)
- [warning] -: F2.diameter = 0.121 low confidence 0.60
- [warning] -: F3.z_start = 0.036 low confidence 0.60
- [warning] -: F3.z_end = 0.17 low confidence 0.60
- [warning] -: F3.diameter = 0.193 low confidence 0.60
- [warning] -: F4.z_start = 0.17 low confidence 0.60
- [warning] -: F4.z_end = 4.3 low confidence 0.60
- [warning] -: F4.diameter = 0.199 low confidence 0.60
- [warning] -: F5.z_start = 4.3 low confidence 0.60
- [warning] -: F5.z_end = 4.65 low confidence 0.60
- [warning] -: F5.diameter = 0.157 low confidence 0.60
- [warning] -: F6.z_start = 4.65 low confidence 0.60
- [warning] -: F6.z_end = 5.105 low confidence 0.60
- [warning] -: F6.diameter = 0.235 low confidence 0.60
- [warning] -: F7.z_start = 5.105 low confidence 0.60
- [warning] -: F7.z_end = 5.13 low confidence 0.60
- [warning] -: F7.diameter = 0.25 low confidence 0.60
- [warning] -: F8.z_start = 5.13 low confidence 0.60
- [warning] -: F8.z_end = 5.4 low confidence 0.60
- [warning] -: F8.diameter = 0.235 low confidence 0.60
- [warning] -: F9.z_start = 5.4 low confidence 0.60
- [warning] -: F9.z_end = 5.4 low confidence 0.60
- [warning] -: F9: open question: cutoff tool and sub-spindle pickoff not defined
- [warning] -: material condition (annealed/hardened) unknown

## Cutting parameters versus qualified envelope (UNKNOWN)
- [warning] -: no qualified SFM/feed envelope for this material condition in the setup record

NC sha256 058161051e7845217d6b828de7a1b8a323cf9084ec961c45991450d8aadc69b1  manifest sha256 eb4f3a50bf8a9d9b934c9d9b257ed51903c60a512f0e1f925119b1f1a09b4abb  swissnc 0.1.0
backplot -> examples\o3201_friend.backplot.svg
