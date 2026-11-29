# SwissNC Studio — Windows evaluation 0.2

## Start

1. Copy `SwissNC-Evaluation.exe` to a folder on your Windows 10/11 x64 PC and double-click it.
2. The launcher opens the application in your default browser. Keep the launcher window open.
3. No Python installation or cloud API key is required. Jobs are stored under `%LOCALAPPDATA%\SwissNC`.

This is a portable, unsigned evaluation executable, not a production-qualified machine controller.
The browser connects only to a local server. It does not require a website account.

## Try it immediately without AI

Select **Manual requirements / demo** in Local AI setup and save. Open **Requirements (manual)**,
click **Load simple demo**, then **Start job**. Inspect 3D simulation, Verification, Requirements,
and Plan. The demo ends in a **Question**, because the machine profile and cutting limits are not yet
confirmed for your machine; NC export stays locked. The diagnostic bundle, which includes the draft
program, is available. Export unlocks after a **Go** and the four-item review.

## Read your own drawing locally

1. Install and start Ollama using the link in Local AI setup. This is a separate local model runtime.
2. Click **Check connection**. Choose a vision model, initially `qwen3-vl:8b-instruct`.
3. Click **Download model**. Internet access and several GB of free disk space are needed for this first download.
4. Select **Local AI (Ollama)** and **Save setup**. Use the default deterministic turning rules initially.
5. Clear any demo features from the manual form. Upload one part's PDF/PNG/JPG drawing.
6. Enter material, material condition, stock size and any setup notes. Optionally attach one matching `.nc` reference file.
7. Choose Generate, select the available Star machine/setup, and start the job.
8. Answer essential questions if the drawing is incomplete.
9. Check each value the model read against the drawing: select it, press Enter if it is right or correct
   it first, confirm the material and that nothing is missing, and enter your name. Anything left open
   ends in a **Question**. The app then plans from your values and runs separate drawing and NC reviews.
10. Review the finished simulation and evidence. Required AI failures or mismatches block approval; they cannot waive failed deterministic checks.

Models are NOT included inside the executable. Model quality and speed depend on the PC and drawing;
the app does not claim that a particular model is qualified for CNC. CPU inference can be slow.
Once the model is downloaded, inference, generation, simulation and job storage stay local.
Selecting a separate reviewer model is optional; leaving it blank uses the same model in an independent call.

AI drawing handling is experimental. Live tests found that the 2B model can repeat text until its output
limit, and 8B can omit required fields or raise questionable machining findings. A separate AI call is
not proof of correctness. Blocked drafts remain blocked; review the diagnostic bundle and correct the
requirements in a new job. Expect several minutes per drawing on a laptop GPU, and longer on CPU.

## Scope and interpretation

- One machine template: Star SV-32JII / FANUC 18i-TB, default OD turning tool. Inspect its unconfirmed assumptions.
- HEAD1 inch-program generation only. Metric drawing dimensions are converted to inches. Imported metric NC is explicitly blocked.
- The 3D display revolves the verified 2D stock cross-section; it is not a full 3D machine collision engine.
- Playback is at NC motion boundaries; speed is blocks per second, not predicted cycle time.
- Tool thickness in the viewer is illustrative. The collision engine uses the configured 2D insert/holder envelopes.
- Full-machine bodies, HEAD2, pick-off, cut-off, live tooling and threading are not qualified here.
- Inside corners may keep the fillet of the tool nose radius; anything more fails. Very short features may remain unverified.
- The planner does not guarantee minimum machining time or an optimal strategy.
- A Go is a conditional result within the model, for a supervised first part, not a production release. Shop setup confirmation and controlled prove-out remain necessary.
- The reference program starts with unknown positions unless established in the NC; generated code assumes the configured reference start.
- Editing the program, requirements or setup invalidates its review record. Run a new job after changes.

## Send feedback

Download the diagnostic bundle from **Review & export**. It contains inputs, draft NC, requirements,
plans, machine snapshot, simulation/checks, AI findings and the current approval record.
It includes the original drawing; share only with the intended reviewer.

Tell us whether dimensions were read correctly, what machining changes you would make, and the time
you normally spend programming this part. Do not run a blocked draft to test the software.

## Troubleshooting

- Cannot reach Ollama: start its Windows application, then Check connection.
- Model not found: download the exact model name selected; choose a vision-capable model for drawings.
- No NC generated: read the job error; provide missing requirements or correct the unsupported operation.
- Startup problem: `%LOCALAPPDATA%\SwissNC\application.log` contains the application log.
- Closing/restarting during a job stops it. The saved job is marked failed on the next launch.
- PDF limit: 8 pages per file, 12 images/pages per model call; split large documents by part.

## Build from source

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts/collect_licenses.py
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm SwissNC.spec
.\dist\SwissNC-Evaluation.exe --self-test --data-dir data/desktop-smoke --report dist/self-test.json
```

The built executable contains application assets and third-party notices, not your saved jobs, settings, API keys or model weights.
