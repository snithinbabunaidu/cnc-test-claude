# Machine profile provenance

Confidence: HIGH = manufacturer document read directly; MEDIUM = manufacturer document for a sibling machine,
or reputable secondary source; LOW = forum or inference. Everything MEDIUM or LOW is `verified: false` in
`machines/star_sv32jii_fanuc18itb.yaml` until the shop confirms it.

| Profile field | Value | Source | Confidence |
| --- | --- | --- | --- |
| G-code system | A (X/Z absolute, U/W incremental, G90 = OD cycle, G98/G99 feed modes) | FANUC B-63524EN/01 Table 3 and section 8.1; Star SV-20 manual uses X/U Z/W with G98/G99 | HIGH for FANUC, MEDIUM that the Star is parameterized to A |
| Power-on modal state | G40, G97, G99 (FPM=0), G18 via parameter 3402 | FANUC B-63524EN/01 p.64, B-63530EN/02 parameter 3402 | HIGH |
| Rapid interpolation | parameter 1401#1 LRP: 0 per-axis, 1 linear | FANUC B-63530EN/02 | HIGH that the parameter exists; UNKNOWN value on this machine |
| G28 behavior | intermediate point then reference; `G28 U0 W0` = from current position | FANUC B-63524EN/01 pp.120-121 | HIGH |
| G28 axes | only the axes named in the block return | FANUC 0i-D manuals, which describe G28 axis by axis: B-64304EN-2/01 p.136 caution 8 (specified and un-specified axes), B-64303EN-1/02 p.484 | MEDIUM (sibling control, no single sentence states it) |
| G28 path | to the intermediate point as G00 (1401#1); on to the reference straight only if 1401#1 = 1 and 1015#4 (ZRL) = 1, else each axis on its own | FANUC B-63530EN/02 parameter 1015 p.47, 1401 p.66; 0i-D B-64303EN-1/02 section 4.3 pp.327-328 | HIGH that the parameters exist; UNKNOWN values on this machine |
| G71 two-block format, Type I/II rules | first P block with X only = Type I; X and Z = Type II; Z must be monotonic; up to 10 pockets | FANUC B-63524EN/01 pp.192-195 | HIGH |
| G71 Type II availability | option "Multiple repetitive cycle II" exists on 16i/18i | FANUC B-63524EN/01 p.206 | UNKNOWN whether installed |
| G50 S clamp only effective in G96 | | Star SV-20 manual p.173; FANUC p.143 | HIGH |
| Imaginary tool nose, OFR/OFT columns, G41/G42 sides | | FANUC B-63524EN/01 pp.255-269 | HIGH |
| Z convention | Z0 at material front face (G120 Z0), +Z1 feeds the bar out; features at +Z | Star SV-20 manual pp.194, 242-243; SR-32J program on 18i | MEDIUM |
| M08/M09 = C-axis ON/OFF; M25/M26 = coolant | | Star SV-20 HEAD1 M-code table p.204 | MEDIUM (SV-20 table applied to SV-32JII) |
| M10/M11 collet, M20 one-cycle stop, M27 broken tool detect, M40/M41 Z1-Z2 sync, M82/M83 spindle sync, M131/M132 turret, M200-M999 wait | | Star SV-20 manual pp.204-226 | MEDIUM |
| T-code format T100..T900 + T01..T09 wear | | Star SV-20 manual p.38; SR-32J program on 18i control | MEDIUM |
| Two-path HEAD1/HEAD2 with shared turret | | Star SV-20 manual p.38; SV-32 brochure axis diagram; FANUC 2-path chapter 20 | MEDIUM |
| Spindle max 7,000 rpm; 32 mm bar; 310 mm stroke; gang 4 turning tools; 8-face turret | | Star SV-32JII spec sheet 2007.11 | HIGH for the model, unverified for this serial |
| Control = FANUC 18i-TB | | used-machine listing (2006 unit) | MEDIUM |
| 440C annealed ~223 HB, hardened ~60 HRC; cuts best annealed | | Carpenter datasheet | HIGH |
| 440C cutting speeds | 150-200 m/min annealed with carbide (secondary); Star SUS table 40-100 m/min; 430-570 SFM (Machining Doctor) | secondary sources, disagree by 3x | LOW; shop data required |
| Swiss single-pass practice, unsupported length 1-2 bar diameters | | trade articles, SV-32JII owner forum posts | LOW-MEDIUM |

Primary documents:
- FANUC Series 16i/18i/160i/180i-TB Operator's Manual B-63524EN/01: http://www.cncmanuals.com/fanuc/150/series-16i-18i-160i-180i-tb-operators-manual
- FANUC Series 16i/18i-Model B Parameter Manual B-63530EN/02: https://www.drivesul.com.br/template/imagens/manuais/manuais-fanuc/fanuc-series-16i-18i-21i-model-b/Series%2016i-18i%20-MODEL%20B%20-%20Parameter%20Manual.pdf
- Star SV-20 Operation Manual (FANUC 16-TC): https://cncmanual.com/star-sv20-swiss-type-automatic-lathe-operation-manual-fanuc-16-tc/
- Star SV-32JII spec sheet: https://starcnc.com/wp-content/uploads/2016/08/SV-32JII-SpecSheet.pdf.pdf
- Star SV-32J II product page: https://starcnc.com/product/sv-32j-ii/
- Carpenter 440C: https://www.carpentertechnology.com/alloy-finder/440c
