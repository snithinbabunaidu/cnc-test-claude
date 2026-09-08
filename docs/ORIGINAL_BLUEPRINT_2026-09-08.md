**FANUC Swiss CNC: program review and proposed verification system**

Prepared for Nithin Naidu • 8 September 2026

**Decision: the supplied O3201 program is blocked for machine release.** It is an unverified OD-turning draft. It does not describe all the operations needed for the pictured component, and its facing retract presents a stock-intersection concern under its own stated coordinate convention. This document is an engineering assessment and implementation proposal. Controller execution, full machine simulation, physical cutting and comparison with the CTO's program have not occurred.

The review used the supplied program and part rendering, independent agent critiques, numerical checks, manufacturer sources and FreeCAD's own documentation. The dimensional drawing, original CAD, actual setup data and CTO program were unavailable. Nothing in this review establishes the pictured component's dimensional requirements.

The linked [MIT JARVIS account](https://news.mit.edu/2026/can-ai-build-jet-engine-jarvis-challenge-tests-ai-copilots-in-tough-tech-engineering-0714) provides useful context for separating AI assistance from engineering evidence. It is not a qualification study for autonomous CNC programming. The Google redirect could not be resolved; its destination was not assessed.

**The supplied information is a starting configuration, not a complete machining specification.**

| Input | Supplied information | Remaining uncertainty |
| --- | --- | --- |
| Machine | Star SV-32JII Swiss-type automatic lathe | Serial/build configuration, installed accessories, channels, limits and actual setup |
| Control | FANUC 18i-TB | G-code system, options, parameter-dependent behavior and Star-specific sequences |
| Stock | 440C, diameter 0.3750 ±0.0005 in, precision-ground round bar, nominal 12 ft random lengths | Material condition/hardness, actual bar length, straightness, support and qualified speed |
| Turning tool | 5/8-in shank, 35-degree insert, 0.008-in nose radius | Holder and insert identifiers, hand, orientation, grade, chipbreaker, projection and measured offsets |
| Part | One perspective rendering | Drawing revision, dimensions, tolerances, datums, hole depths, surface finish, heat treatment and secondary operations |
| Reference process | CTO reportedly has a program for the same job | Exact operation scope, actual NC, setup sheet and inspection evidence |

Star's [exact SV-32J II page](https://starcnc.com/product/sv-32j-ii/) identifies gang tooling, an eight-station turret, main/subspindles and powered-tool operations. It lists 310 mm standard headstock stroke and 300 mm with the gripping unit. The program's 5.4 in equals 137.16 mm, so its length alone does not establish a stroke violation. Usable travel and support still depend on the setup. The page's standard-stroke inch conversion appears inconsistent with its metric figure; the shop's applicable manual should settle the specification.

**The most concrete motion concern is immediately after facing.**

N0090 ends at the programmed reference position X0 Z0. N0100 then commands a rapid move to X0.390 Z0.050. The comments define positive Z as going into the part. Under that convention, the move has an axial component into remaining material while the tool is still moving outward from the centerline.

For illustration only, a straight interpolation of that move passes through X0.200, Z0.02564. In the stated diameter convention, its reference radius is 0.100 in, inside even the minimum stock radius of 0.18725 in. That is an analytical counterexample to accepting the move merely because its endpoint is outside the bar. This calculation is not a simulation of the actual rapid trajectory or the tool assembly.

The [FANUC-authored 16i-TB/18i-TB manual, B-63524EN/01](https://www.slideshare.net/slideshow/fanuc-18itpdf/251713811), available as a public scan, documents parameter-dependent linear/nonlinear rapid motion and nonlinear reference-return positioning (pp. 43–44). Its G-code tables distinguish systems A/B/C (pp. 37–41). This draft assumes system A. The installed configuration remains unknown. In particular, adding G90 as a generic “absolute mode” fix would be inappropriate without checking the dialect.

**The following findings should become explicit verifier requirements.**

| Area | Finding in O3201 | Evidence strength / required resolution |
| --- | --- | --- |
| Facing retract | N0090 to N0100 moves outward and into positive Z together | Geometric concern under the program's own sign convention. Establish a proven clear path with the actual machine/setup model. |
| Reference return | N0020 and N0300 use G28 U0 W0 without demonstrating the whole path is clear | Unknown initial position and occupied machine volume. A reference destination is not a clearance certificate. |
| Datum and offsets | Comments declare Z0 and diameter mode; T0101 presumes a tool/offset mapping | Comments do not establish machine state. Bind the program to a known setup, coordinate transform and tool table. |
| Roughing cycle | The contour reverses diameter at the neck and flange; N0130 contains both X and Z | Installed G71 behavior must be established. Do not automatically label this an invalid Type I contour. |
| Tool nose | G40 remains active; the radius is supplied in a comment, with no demonstrated compensation calculation | Confirm correctly precompensated coordinates or a qualified compensation strategy. Merely adding G41/G42 is insufficient. |
| Tool access | One OD tool traverses both sides of several shoulders | Verify the complete insert/holder envelope, handedness and available cutting directions. The insert angle alone is insufficient. |
| Swiss support | A full-length roughing/finishing approach is proposed without a support model | Track the guide bushing and stock during each move, including any return of reduced sections into the bushing. Do not assume the whole part is unsupported or that G71 is universally forbidden. |
| Chamfer and stations | Comments explicitly describe assumptions and derived dimensions | The arithmetic can be checked, but each relationship must come from the controlled drawing. |
| After-knurl diameter | N0160 labels 0.199 in as a final size after knurling, but no knurl operation is present | Resolve knurl type, extent, tool and required blank size. The final diameter is not sufficient to determine the blank. |
| Feature completeness | The rendering shows transverse holes and apparent milled details and an end opening; the program has one turning tool | Identify these from CAD/drawing and assign operations. A perspective rendering cannot establish hole dimensions or depth. |
| Finished part separation | No cutoff or complete bar-handling sequence appears | If this is only the OD operation, declare its required initial and final state and link the remaining operations. It is not a complete bar-to-part recipe. |
| Cutting parameters | 150 SFM, 5,000-rpm cap, roughing depth and feeds have no supplied qualification evidence | Resolve actual material condition, tooling and bar/setup limits. Machine maximum speed is only one limit. |

The X-and-Z first-block pattern and diameter reversals are consistent with a Type II convention documented in [Haas's G71 reference](https://www.haascnc.com/service/codes-settings.type=gcode.machine=lathe.value=G71.html). That source explains why an automatic Type I rejection would be premature; it does not establish FANUC/Star compatibility. The applicable installed cycle documentation is still required.

440C condition is consequential: Carpenter describes it as a hardenable alloy reaching approximately HRC 60 after heat treatment. “Precision ground” describes stock preparation and does not establish its hardness. Obtain the material certificate before qualifying machining parameters. [Carpenter 440C](https://www.carpentertechnology.com/alloy-finder/440c).

Some numbers are internally consistent. The stock interval is 0.3745–0.3755 in. An X0.390 reference position gives 0.00725 in nominal radial clearance over maximum-diameter stock, before allowing for tool geometry, offsets or runout. The commanded 0.199-in segment extends from Z0.170 to Z4.300, a length of 4.130 in. Its actual unsupported length cannot be inferred from that span.

**These are programmed profile coordinates, not verified drawing dimensions or predicted finished measurements.**

| Program point | Z, in | X diameter, in | Interpretation from the supplied text |
| --- | ---: | ---: | --- |
| N0130 | 0.000 | 0.121 | Assumed front land |
| N0140 | 0.036 | 0.193 | Chamfer endpoint |
| N0150 | 0.170 | 0.193 | First shoulder station |
| N0160 | 0.170 | 0.199 | Main shaft start |
| N0170 | 4.300 | 0.199 | Main shaft end |
| N0180 | 4.300 | 0.157 | Neck start |
| N0190 | 4.650 | 0.157 | Neck end |
| N0200 | 4.650 | 0.235 | Rear body start |
| N0210 | 5.105 | 0.235 | Flange start station |
| N0220 | 5.105 | 0.250 | Flange OD |
| N0230 | 5.130 | 0.250 | Flange end |
| N0240 | 5.130 | 0.235 | Rear body resumes |
| N0250 | 5.400 | 0.235 | Programmed profile end |

**The recommended product starts with verification of existing programs.**

The first milestone should ingest the CTO's program and the candidate, reconstruct their behavior within an explicitly supported scope, and explain every established difference and unresolved assumption. It should be useful before it generates new NC. A credible early success is detecting a deliberately wrong retract, missing feature or unit error while correctly explaining a known-good case.

The longer-term generation workflow should select qualified operations from a structured plan and translate them through a deterministic machine-specific postprocessor. A postprocessor is the translator from planned tool motion and events into the chosen control's program format. The verifier must inspect the exact emitted NC after that translation, including its expanded cycles and relevant machine events.

| Responsibility | Implementation | Authority |
| --- | --- | --- |
| Requirements extraction | AI assistance plus typed feature/tolerance records with drawing references | May propose interpretations; unresolved dimensions remain unknown |
| CAD and process planning | Parametric geometry plus an agent selecting qualified operation templates | May propose plans and design changes; must preserve the supplied design requirements unless a change is approved |
| Program generation | Deterministic template/postprocessor code, assisted by an agent during development | Produces a candidate tied to source revisions |
| Independent critique | Agent given the original requirements, setup evidence and candidate | Searches for omissions and counterexamples; cannot override failed checks |
| Verification | Controller-aware interpretation, geometric checks, machine/stock simulation and process-envelope rules | Produces separate evidence-backed results |
| Watchdog | Ordinary software checking changed files, configuration drift, stale results and failed jobs | Invalidates stale verification |
| Release gate | Deterministic service enforcing required evidence and file identity | Blocks failure, unknown or unsupported conditions; agents cannot waive it |

Several agents can share one incorrect assumption. Independence should therefore include different checking methods and separately sourced requirements. A critic should not receive the generator's narrative as its only description of the part. Numeric and geometric checks should not simply call the generator's functions and compare the output with itself.

**The verifier has four distinct jobs.**

1. Establish what the final NC means under the supported controller configuration: units, axes, modal state, offsets, tool selection, compensation, cycles and relevant machine events. Unsupported commands, unresolved macros and unknown initial state block the claim that execution is understood.
2. Check the entire modeled motion and state sequence: stock, tools and holders, guide bushing, chucks, turret and subspindle as applicable; travel limits; cutting versus rapid motion; and workholding/synchronization constraints.
3. Compare the resulting geometry and operation coverage with independently established requirements. Report missing material, excess material, omitted features and tolerance checks separately. Simulation discretization and uncertainty must be small enough for the claimed tolerance; a coarse visual mesh cannot certify a fine dimensional requirement.
4. Confirm that the requested process stays within qualified material, tool, support and operating limits. Actual offsets, wear, chatter, chip evacuation, heat-treatment effects and physical dimensional acceptance require suitable setup/process evidence and measurements.

The permitted conclusion is specific: “These properties passed within this modeled and qualified envelope.” A simulation pass by itself does not prove every real-world manufacturing outcome.

Every result should include the check identifier, status, affected NC blocks and features, evidence references, limits/assumptions, software versions and exact input/output hashes. Use PASS, FAIL, UNKNOWN and UNSUPPORTED for individual checks. UNKNOWN and UNSUPPORTED block any release requiring that check. Keep “verified within model” separate from “qualified for production.”

For this case, a truthful current report would say: dimensional requirements UNKNOWN; full feature coverage INCOMPLETE; N0100 rapid path BLOCKED pending resolution; installed cycle and machine semantics UNKNOWN; full machine simulation NOT RUN; physical qualification NOT ESTABLISHED; overall machine release BLOCKED. This is a proposed report representation of the present review, not output from an implemented verifier.

**Existing tools deserve an evaluation before custom simulation development.**

| Tool / source | Useful role | Boundary for this project |
| --- | --- | --- |
| [FreeCAD CAM documentation](https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/CAM_Workbench.md) | Explains CAD/CAM jobs, operations and postprocessing; FreeCAD can be useful for part geometry and CAD automation | The linked documentation repository is archived and includes old limitations. It is not an installed Star postprocessor or machine qualification. |
| [FreeCAD operation assessment](https://github.com/FreeCAD/FreeCAD/blob/main/src/Mod/CAM/Roadmap/Functionality/Operation%20Configuration.md) | Evidence for evaluating current native CAM scope | Its lathe section remains a placeholder. The inspected sources do not demonstrate a supported production Swiss workflow for this configuration. |
| [FreeCAD simulation assessment](https://github.com/FreeCAD/FreeCAD/blob/main/src/Mod/CAM/Roadmap/Functionality/Simulation%20and%20Verification.md) | Describes its inspection and simulation coverage | It distinguishes internal toolpath commands from postprocessed NC and lists collision/error detection as absent in that assessment. Do not treat it as proof of final Star/FANUC execution. |
| [Star NC Assist](https://starcnc.com/product/nc-assist/) | Machine-oriented templates, comparison, backplot and synchronization displays | Its published list does not explicitly confirm SV-32JII/F18i-TB; compatibility and inch support need confirmation. |
| [FANUC CNC Guide](https://www.fanucamerica.com/products/software/cnc/cnc-guide) | Controller simulation and program testing | Exact 18i-TB support and the Star integration must be established; a generic training setup is insufficient. |
| [Vericut machine simulation](https://vericut.com/products/cnc-machine-simulation) and [AUTO-DIFF](https://vericut.com/products/auto-diff) | Final-NC machine simulation and comparison of simulated material removal with CAD | Evaluate the actual machine/control model, cycle support, interface and coverage before selection. Vendor descriptions do not qualify this particular setup. |

FreeCAD is actively developing its CAM capabilities; a [September 2026 update](https://blog.freecad.org/2026/09/02/wip-wednesday-2-september-2026/) discusses 3+2 machining and machine definitions. The evaluation should be version-specific rather than repeating old claims that it only handles basic three-axis work.

**Comparison with the CTO program should be behavioral.**

First confirm that the two programs cover the same operations and begin from equivalent declared machine/setup states. Then compare feature coverage, expanded motions, remaining material, workholding transitions, tool use and supported process limits. Different code can produce equivalent results; similar text can conceal a critical changed sign. The drawing remains the acceptance authority. A proven program supplies valuable reference evidence when accompanied by its actual setup and inspection results.

One working example is not a sufficient validation dataset for arbitrary parts. Record how the system behaves on held-out examples and on deliberately corrupted programs. Track false acceptance, false rejection, unsupported cases, human review time, first-part conformity and rework. Measure the eight-hour baseline by activity before promising savings: interpreting the drawing, choosing the process, setting tools, writing NC, proving out and inspecting may have very different costs.

**Proposed repository layout, ready for implementation after the input package is supplied:**

| Folder | Contents |
| --- | --- |
| `docs/` | Scope, architecture decisions, supported claims and validation plan |
| `inputs/` | Controlled drawings/CAD, permitted reference NC and original source records |
| `requirements/` | Feature IDs, units, dimensions, tolerances, source references and unresolved questions |
| `machines/star_sv32jii/` | Versioned control dialect, kinematics, installed options, event definitions and limits |
| `setups/` | Stock position, guide bush/chucks, tool assemblies, offsets and qualified process envelope |
| `planning/` | Structured operation plans and feature-to-operation mapping |
| `templates/` | Qualified machining patterns with declared preconditions and postconditions |
| `posts/` | Deterministic machine-specific NC emission and version history |
| `verification/` | Parser/interpreter boundary, checks, simulator adapters, geometry comparison and release rules |
| `orchestration/` | Agent instructions, model adapter, job scheduling and access boundaries |
| `tests/` | Baselines, held-out cases, mutation cases and expected check results |
| `reports/` | Reproducible evidence tied to exact revisions and file hashes |

A private repository is appropriate for the initial collaboration. Keep company drawings, NC and setup data under the company's authorized access rules. Use a configurable model adapter and verify the available API model identifier during implementation. Persist authoritative engineering knowledge in versioned records; model memory and persuasive prose should not supply missing machine facts.

**The first test suite should try to defeat the verifier.**

| Deliberate fault | Expected behavior |
| --- | --- |
| Change inches to millimeters without converting data | Block inconsistent dimensions/units |
| Interpret diameter coordinates as radius | Block geometry mismatch |
| Reverse Z or move the datum | Block motion/geometry inconsistency |
| Insert an unsafe rapid like the disputed facing retract | Identify the intersecting move within the supported model |
| Remove a required shoulder or hole operation | Report incomplete feature coverage |
| Change a tool offset or holder | Recheck clearance and invalidate prior evidence |
| Use an unmodeled cycle, macro or M-code | Return UNSUPPORTED; never silently skip it |
| Change stock to its maximum allowed diameter | Recompute clearance against the input interval |
| Change an applicable chuck/synchronization event | Block an invalid modeled machine-state sequence |
| Alter posted NC after verification | Reject the stale report/file hash |

These are proposed acceptance tests. Passing them would demonstrate coverage of those cases, not universal CNC safety.

**The staged build should remain narrow enough to validate.**

Start with the read-only program audit and requirements manifest. Next qualify one machine configuration, one setup family, a known 440C condition, a restricted tool set and a small set of axisymmetric operations. Generate variations from qualified templates and check the emitted NC independently. Unsupported part features must remain visible as unfulfilled requirements. Expand into the pictured component's secondary operations only as their planning, machine-state and simulation support are qualified.

The credible target is reducing routine line-by-line code review for that defined class of work. Initial machine/process qualification, setup confirmation and first-part measurement establish the evidence that later automation relies on. A software watchdog does not replace the machine's physical safeguards.

The next input package is: the dimensioned drawing and STEP/native CAD with revision; the CTO's exact NC plus all called subprograms and applicable channels; its setup/tool/offset information and any inspection record; the actual Star/FANUC programming references and installed-option information; and the 440C material certificate. Begin with the drawing and CTO program to establish scope and a concrete comparison.
