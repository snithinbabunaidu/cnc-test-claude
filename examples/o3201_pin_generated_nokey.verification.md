# Verification report

Release: **FAIL**

- coverage: FAIL - 6/9 features covered; 3 declared unfulfilled (second operation or other tool)

| Check | Status | Summary |
| --- | --- | --- |
| Tokenization and program structure | PASS | 109 lines, 0 issue(s) |
| Controller dialect coverage | PASS | all codes modeled |
| Units, plane and modal start state | PASS | consistent |
| Position knowledge along the program | PASS | all move start points known |
| Spindle and feed state during cutting | PASS | consistent |
| Rapid moves and tool body versus stock | PASS | no rapid or holder contact with modeled stock |
| Guide bushing support during cutting | WARN | 43 cut(s) with pre-machined bar in the bushing (policy: warn) |
| Finished profile versus requirements | WARN | max radial deviation 0.0000 in |
| Feature coverage | FAIL | 6/9 features covered; 3 declared unfulfilled (second operation or other tool) |
| Requirements completeness | WARN | 9 features, 28 caveat(s) |
| Cutting parameters versus qualified envelope | UNKNOWN | no envelope on file |

## Units, plane and modal start state (PASS)
- [warning] -: G18 (ZX plane) not stated; arcs would rely on the default
  - assumptions: diameter programming (X = diameter) per machine profile

## Guide bushing support during cutting (WARN)
- [warning] N0240: cutting at Z4.645 while the bar inside the guide bushing (Z > 4.745) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0290: cutting at Z0.020 while the bar inside the guide bushing (Z > 0.120) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0450: cutting at Z0.038 while the bar inside the guide bushing (Z > 0.138) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0460: cutting at Z0.039 while the bar inside the guide bushing (Z > 0.139) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0470: cutting at Z0.040 while the bar inside the guide bushing (Z > 0.140) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0480: cutting at Z0.041 while the bar inside the guide bushing (Z > 0.141) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0490: cutting at Z0.042 while the bar inside the guide bushing (Z > 0.142) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0500: cutting at Z0.043 while the bar inside the guide bushing (Z > 0.143) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0510: cutting at Z0.044 while the bar inside the guide bushing (Z > 0.144) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0520: cutting at Z0.172 while the bar inside the guide bushing (Z > 0.272) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0530: cutting at Z0.172 while the bar inside the guide bushing (Z > 0.272) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0540: cutting at Z0.172 while the bar inside the guide bushing (Z > 0.272) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0550: cutting at Z0.173 while the bar inside the guide bushing (Z > 0.273) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0560: cutting at Z0.174 while the bar inside the guide bushing (Z > 0.274) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0570: cutting at Z0.175 while the bar inside the guide bushing (Z > 0.275) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0580: cutting at Z0.176 while the bar inside the guide bushing (Z > 0.276) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0590: cutting at Z0.176 while the bar inside the guide bushing (Z > 0.276) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0600: cutting at Z0.177 while the bar inside the guide bushing (Z > 0.277) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0610: cutting at Z0.178 while the bar inside the guide bushing (Z > 0.278) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0620: cutting at Z4.650 while the bar inside the guide bushing (Z > 4.750) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0630: cutting at Z4.650 while the bar inside the guide bushing (Z > 4.750) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0640: cutting at Z4.650 while the bar inside the guide bushing (Z > 4.750) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0650: cutting at Z4.651 while the bar inside the guide bushing (Z > 4.751) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0660: cutting at Z4.651 while the bar inside the guide bushing (Z > 4.751) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0670: cutting at Z4.652 while the bar inside the guide bushing (Z > 4.752) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0680: cutting at Z4.653 while the bar inside the guide bushing (Z > 4.753) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0690: cutting at Z4.654 while the bar inside the guide bushing (Z > 4.754) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0700: cutting at Z4.654 while the bar inside the guide bushing (Z > 4.754) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0710: cutting at Z4.656 while the bar inside the guide bushing (Z > 4.756) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0720: cutting at Z4.656 while the bar inside the guide bushing (Z > 4.756) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0730: cutting at Z4.658 while the bar inside the guide bushing (Z > 4.758) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0740: cutting at Z5.105 while the bar inside the guide bushing (Z > 5.205) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0750: cutting at Z5.106 while the bar inside the guide bushing (Z > 5.206) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0760: cutting at Z5.106 while the bar inside the guide bushing (Z > 5.206) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0770: cutting at Z5.106 while the bar inside the guide bushing (Z > 5.206) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0780: cutting at Z5.107 while the bar inside the guide bushing (Z > 5.207) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0790: cutting at Z5.108 while the bar inside the guide bushing (Z > 5.208) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0800: cutting at Z5.108 while the bar inside the guide bushing (Z > 5.208) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0810: cutting at Z5.109 while the bar inside the guide bushing (Z > 5.209) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0820: cutting at Z5.110 while the bar inside the guide bushing (Z > 5.210) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0830: cutting at Z5.111 while the bar inside the guide bushing (Z > 5.211) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0840: cutting at Z5.112 while the bar inside the guide bushing (Z > 5.212) has already been machined below stock diameter: unsupported cut, chatter and size error risk
- [warning] N0850: cutting at Z5.113 while the bar inside the guide bushing (Z > 5.213) has already been machined below stock diameter: unsupported cut, chatter and size error risk
  - assumptions: tool-to-bushing gap 0.1 in from the setup record; bushing sized to nominal stock diameter; policy 'warn': strict fails release, warn reports only (bushing_support_policy in the machine profile)

## Finished profile versus requirements (WARN)
- [info] -: feature F5 (Z4.300..Z4.650) declared unfulfilled by the plan: not judged here
- [info] -: feature F8 (Z5.130..Z5.400) declared unfulfilled by the plan: not judged here
- [info] -: feature F9 (Z5.400..Z5.400) declared unfulfilled by the plan: not judged here
- [warning] -: step at Z0.170 is only 0.0060 in on diameter: with this nose radius it is a blend, simulated mid-point at Z0.1682 (-0.0018 in)
- [warning] -: step at Z5.105 is only 0.0150 in on diameter: with this nose radius it is a blend, simulated mid-point at Z5.1036 (-0.0014 in)
- [info] -: inside corners carry a fillet of about the nose radius (0.010 in zone excluded); if the drawing requires sharper inside corners a different tool is needed
  - assumptions: ideal tool geometry from setup; no deflection, wear or offset error; nose radius modeled in the swept insert (G40 imaginary tip convention); inside-corner exclusion zone 0.010 in

## Feature coverage (FAIL)
- [error] -: feature F5 (neck: dia .157 neck) NOT MADE by this program: starts at a +Z-facing shoulder at Z4.300 (dia 0.1990 to 0.1570); needs a grooving or back-turning tool; material left at the larger diameter
- [error] -: feature F8 (od_cylinder: dia .235 tail) NOT MADE by this program: starts at a +Z-facing shoulder at Z5.130 (dia 0.2500 to 0.2350); needs a grooving or back-turning tool; material left at the larger diameter
- [error] -: feature F9 (cutoff: part off at 5.400) NOT MADE by this program: cutoff needs a tool/operation not in this setup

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
- [info] N0110: at X0.0100 the requested 180 SFM needs 68755 rpm; clamped to 6000 rpm -> 16 SFM effective
- [info] N0440: at X0.0876 the requested 180 SFM needs 7849 rpm; clamped to 6000 rpm -> 138 SFM effective
- [info] N0450: at X0.0876 the requested 180 SFM needs 7849 rpm; clamped to 6000 rpm -> 138 SFM effective
- [warning] -: no qualified SFM/feed envelope for this material condition in the setup record

NC sha256 84bdd18ace2cbe546f7bb383c5601716d4891c818c397858ddd79e13c3cc5914  manifest sha256 eb4f3a50bf8a9d9b934c9d9b257ed51903c60a512f0e1f925119b1f1a09b4abb  swissnc 0.1.0