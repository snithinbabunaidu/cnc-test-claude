# Questions for the shop (the friend and the CTO)

These are the facts the software cannot derive and will not guess. Each one changes what the generator
emits or what the verifier is allowed to claim. Answers go into `machines/star_sv32jii_fanuc18itb.yaml`
(and flip its `verified: false` flags) or into the job's notes.

## Blocking for any real program

1. The dimensioned drawing (PDF), with revision and title-block tolerances. A rendering is not enough.
2. Material certificate or at least the condition of the 440C bar: annealed or hardened, and hardness.
3. The setup: which gang station holds the 35 degree tool, holder part number (lead angle), insert part number
   (nose radius, grade), measured tool-to-bushing distance, any other tools on the gang and turret.
4. Coolant and C-axis M codes on this machine (the SV-20 manual says M25/M26 coolant and M08/M09 C-axis).
5. T-code convention on this machine (T100 + T01, or T0101).
6. The shop's HEAD1/HEAD2 program wrapper: G120, collet codes, wait codes, cut-off, pick-off. We slot the
   machining section into it; we do not invent it.

## Decides the strategy

7. Is re-entering a turned section into the guide bushing acceptable for this part (multi-pass roughing),
   or must every section be finished in a single feed-out pass? (`bushing_support_policy: warn|strict`)
8. What depth of cut per pass do you trust for this insert in this material? The planner defaults conservative.
9. Is a grooving or back-turning tool available for the neck at Z4.300 and the flange back face at Z5.130?
   With only the right-hand OD tool those shoulders come out tapered.
10. The after-knurl diameter: knurl type, tool, and the blank diameter you knurl from.
11. Cross holes and any milled features: live tool availability, or are they a secondary operation?

## Decides what the verifier may claim

12. FANUC parameter 1401#1 (linear vs per-axis rapid), parameter 1015#4 (the same choice for the return
    stretch of G28) and whether G71 Type II is installed.
13. Reference position and safe start position in work coordinates for this setup.
14. Qualified cutting data: the SFM and feed ranges you consider proven for 440C in the actual condition.
15. The CTO's proven program for this part with its setup sheet and a first-article inspection, so the two
    programs can be compared behaviorally and the verifier can be calibrated against a known-good case.

## About the eight hours

To know where automation saves time, we need the split: reading the drawing, choosing the process, setting
tools, writing the NC, proving out, inspecting. The tool attacks the middle three; it cannot touch tool setting
or inspection.
