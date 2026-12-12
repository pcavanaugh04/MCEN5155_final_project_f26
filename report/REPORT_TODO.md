# Report status and to-do list

Review of `main_project_web_page.html` against the repo as of 2026-12-11.
Line numbers are approximate (they shift as the HTML is edited).

## 00. Pipeline-value pass (2026-12-11, rule: pipeline data wins over text)

Corrected to final-run values (`optimization/results/nsga2_pipeline_20261130_014932/`):
- §3 normalization: the original design is 113 MPa / S 1.6 / 717 mm (was ~70 / ~2 / ~700).
- §4.2 and §5.5 mesh: about 130k nodes per spring, the median (was ~100k).
- §4.5 and §10 run time: about 2 min, median 125 s over the 1,090 designs actually simulated (was ~80 s). The other 425 were reused from the single-spring cache.
- §8 frequency: the original is about 780 Hz (was ~630). Reaching 1.5 kHz needs k_ax ≈ 468 N/mm ≈ 37 N (was 444 / 35).
- Hero caption: 9 springs × one 1.5 mm, 35° beam. The hero image matches the render of this design.
- Figure 12 now uses `pareto_front_final_run.png`. `final_pareto.png` (an older run) is still used as the Video 1 poster.
- Deleted `report/code/optimization/pipeline_runs`, `report/code/meshes` and `report/code/runs`. `report/code/` is now 41 MB, of which 26 MB is `optimization/renders/`.

Confirmed consistent with the code: 152,880 grid / 16,368 buildable (10.7 %), beam scale 1.55 / 1.47, Goodman limit 442 MPa, single-spring reuse about 28 % (text says ~30 %).
Not checkable from the data (left as written): §5.5 time breakdown percentages, "65 Abaqus results", warm-start 67 vs 11, beam-model frequency estimate within 0.3 %.
Figure 8 still shows a 175 MPa peak vs. 112.6 MPa in the pipeline for the original design. Replace the image, or say which design/mesh it shows.

## 0. Latest changes (2026-12-11)

- Table 5 (single-spring vs. whole ring) has been removed. The old Table 7 is now **Table 5**, filled with the lowest-J design vs. the original, including the constraint values.
- The summary headline is filled in: stress +31 %, S about ×16, cut length −54 %.
- The NSGA-II text now says population 50 × 100 generations (§5.2 and §10).
- §4.4 still says "We verified Eq. (9) against a model of the whole ring (`check_one_spring.py`)", but there are no numbers to back it now. Keep it only if that check was actually run.
- **`report/code/` is 2.6 GB.** It holds `optimization/pipeline_runs/` (36 Abaqus run folders with .odb/.stt files of 100–380 MB each), plus `meshes/` and `runs/`. Delete those before zipping. The source code and CSVs are only a few MB.

## 1. Already fixed (obvious placeholders)

- Page `<title>`, H1 title, alt text, and the captions for Figures 3, 4, 7 and 9: brackets removed.
- `images/Annotated-Flexure.txt` was really a PNG. It has been renamed to `.png` and the `<img>` now points to it (before this it showed as a broken image).
- Section 4.1: wrote the "why implicit geometry suits automation" sentence, plus the pipeline-history paragraph (STEP + Abaqus/CAE in `Abaqus Automated Sim/evaluate_flexure.py`, later replaced by direct VCAD meshing).
- Figure 7 caption: it claimed the image showed boundary conditions, but `MeshEx.png` shows only the mesh. The caption now describes what is in the picture.
- `<figure class=wide>` now has quotes.
- **Table 4** filled in from `python beam_model.py` (all three checks agree to < 0.001 %). The caption now names the test case.
- **Figure 10 (convergence)** added in §7.2 from the final run's `convergence.png`. This closes the Figure 10 numbering gap.
- `code/pareto_designs.csv` (181 designs) and `code/all_evaluations.csv` (2,673 rows) were copied from the final run and linked in §11.
- `images/pareto_front_final_run.png` was copied in (not used yet). It is the final run's own Pareto plot, a candidate to replace `final_pareto.png` (see §4).

## 2. Placeholders that need team input

| Line | What's there | What's needed / data we have |
|---|---|---|
| 28 | `[Team Name]` in the top bar | A team name, or a short title such as "Ring Flexure Optimization". |
| 94 | Hero caption "1 springs of 1 folded beams" | Use the real selected design. **Check the hero image first:** `best-design.svg` / `Best-Design.png` don't obviously look like the lowest-J design (9 springs × 1 beam, 1.5 mm, 35°, 0.5 mm). |
| 110 | Headline result | From the final run (see §3), lowest-J vs. original: stress 112.6 → 147.5 MPa (**+31 %, worse**), S 1.60 → 25.2 (×15.7), cut 717 → 327 mm (−54 %). Decide whether this is the design you want to headline (see §4). |
| 396 | Why weights 0.5 / 0.3 / 0.2 | Team rationale. |
| 465 | Fig. 8 caption, "point out where the peak occurs" | The contour peaks at about 175 MPa near the beam–connector root. That is not the 112.6 MPa the pipeline records for the original design, so confirm which design and mesh this image shows. |
| 550 | Warm start "67 vs 11", replace or confirm | Confirm from the beam-model test logs, or reword. |
| 595 | Fabrication paragraph | We have photos of four **3D-printed plastic prototypes** (`images/processed-*.jpeg`, currently unused) and an untracked `export_stl.py`. Describe those, say no EDM part was quoted, and add the photo. |
| ~615 | Table 5 is empty | Run `python check_one_spring.py` (needs Abaqus). Table 4 is done. |
| 630 | Video 1 caption | `Dashboard-Pareto.mp4` looks like a dashboard screen recording, not `animate_pareto.py` output. Make the caption describe what the video actually shows. |
| 635, 639 | Figs. 11, 12 captions | Interpretation of the front and the design patterns. |
| 645–652 | Table 7 (selected vs. original) | Numbers are in §3 below. Pick the design first. |
| 660, 675, 687–688 | Discussion, limitations, conclusions | Team writing. |
| 706, 708 | `[CPU]`, `[X h]`, "24 × 20 run" | CPU model and wall time of the final run (see §4 on 24 × 20). |
| ~778–781 | File links | CSVs are done. Still needed: create `code/MCEN5155_final_project_f26.zip`, and add the GitHub URL or remove that line. |
| 803, 807 | Refs 11 (OpenVCAD), 14 (Ti-6Al-4V datasheet) | Citations. Refs 11–14 are also **never cited in the text**: add `[11]`–`[14]` where VCAD, Abaqus, Goodman and the material values appear. |
| 817–820 | Team contributions | Each member's contributions. |

## 3. Data available from the final run

Source: `optimization/results/nsga2_pipeline_20261130_014932/` (the largest run: 2,673 designs looked at, 2,360 new simulations, 494 feasible, 181 Pareto, 1,143 rejected by geometry, 15 mesh failures).

| | Original (12/3, 0.5/25°/0.5) | Lowest J (9/1, 1.5/35°/0.5) | Best stress (15/9, 0.3/14°/0.4) | Best cut (9/1, 0.3/13°/0.3) |
|---|---|---|---|---|
| σ_max [MPa] | 112.6 | 147.5 | 56.4 | 231.3 |
| S | 1.60 | 25.2 | 1.12 | 2.59 |
| Cut [mm] | 717 | 327 | 1378 | 179 |
| k_ax [N/mm] | 126.9 | 101.6 | | |
| F_act [N] | 10.2 | 8.1 | | |
| f1 [Hz] | 781 | 699 | | |
| Goodman n_f | 5.89 | 4.50 | | |

## 4. Text that contradicts the code or data (fix these)

- **NSGA-II settings (§5.2, §10):** the report says population 24, 20 generations (≈480 designs). `config.py` has `NSGA2 = {"pop_size": 50, "n_gen": 100}`, and the final run looked at 2,673 designs. The `final_pareto.png` colorbar only goes to about generation 19 and its maximum S is about 15, so **that figure comes from an earlier, smaller run** than the 181-design front in the results folder. Regenerate it from the final run, or state which run it shows.
- **Original-design numbers:** §3 says stress is about 70 MPa. §8 says f1 is about 630 Hz. The pipeline data gives **112.6 MPa and 781 Hz** (k_ax = 126.9 N/mm). Update both, and the "Frequency vs. actuator force" paragraph.
- **Mesh size and runtime (§4.2, §4.5, §10):** the report says about 100k nodes and about 80 s per design. The final run's median is about **129k nodes and 104 s** (up to about 180 s).
- **Comparison methods (§5.4):** there are **no results** for random / GA / SLSQP with the pipeline, only NSGA-II runs. Either run them (random 200 designs ≈ 6 h; GA ≈ 480) and add a methods-comparison figure/table, or shrink §5.4 to "implemented, not run at scale" and drop "four optimization methods" from the conclusions.
- **Selected-design story:** the summary says "lowers peak stress by X %", but the lowest-J design *raises* stress by 31 %. J is dominated by S, which jumps ×15. Either explain the trade-off honestly, or choose a different design from the front (e.g. one with lower stress *and* higher S than the original) and justify the choice.
- **Single-beam selected design:** a design with 1 beam per spring isn't "folded". Hero/Fig. 2 wording ("serpentine", "folded beams") should acknowledge the optimizer moved away from folding.

## 5. Structural issues

- **Missing files (checker ERRORs):** `presentation/final_presentation.pdf` and `.pptx`. `code/` only has a README. The assignment requires the code to be inside the zip.
- **Figure and table numbering skips:** Figure 6 and Table 6 are still missing (Figure 10 is now the convergence plot). Renumber, or add a methods-comparison figure/table.
- **Unused media to delete before zipping:** all `*_placeholder.svg`, `videos/pareto_placeholder.mp4`, `video_poster.svg`, `hero_placeholder.svg`. Decide what to do with `Initial-Design.png`, `Best-Design.png`, `pipeline_flowchart.svg` (finished, but the page uses `Pipeline-setup.png` instead), and `videos/Picture1.gif`.
- **`Dashboard-Pareto.mp4` is 12.9 MB:** OK under the 20 MB guidance.
- `HOW_TO_EDIT.md` refers to the folder as `AMDS_Final_Report/`, but here it is `report/`. This is cosmetic.

## 6. Adding the interactive dashboard

Most of the work is already done: `optimization/dashboard.html` has a **static snapshot mode**. `publish.py` writes `dashboard.html` + `data.js` + `renders/`, and the page opens from `file://` with no Python. The problems for the report are these:

1. **Plotly comes from a CDN** (`dashboard.html` line 7). This breaks the "opens in Firefox with no internet" rule. Download `plotly-2.35.2.min.js` (~3.6 MB) once, save it as `report/dashboard/plotly.min.js`, and change the `<script src>` to the relative path. (Optionally use the smaller `plotly-basic` build, about 1 MB, if only scatter plots are used.)
2. **Generate a snapshot into the report:** from `optimization/`, run
   `python publish.py --results evaluations_pipeline_1ec21a5d.jsonl --folder ../report/dashboard`. This gives `report/dashboard/{dashboard.html, data.js, renders/, data/}`.
   - Leave out or slim down `data/` (raw jsonl and config) if size matters. Check the size of `renders/`, since pictures are only published for Pareto designs plus the original.
   - Turn off the 60 s `data.js` reload / "live" text for a frozen report (small edit; `STATIC` mode already detects `file://`).
3. **Link or embed it in the main page:**
   - Simplest: a button in the hero quicklinks and in §7.2 / §11 → `dashboard/dashboard.html`.
   - Inline: `<iframe src="dashboard/dashboard.html" style="width:100%;height:700px">` in §7.2. Firefox allows a `file://` iframe in the same folder tree, but **test it offline in Firefox**, because some `file://` security settings block it. Keep the link as a fallback.
4. **Run `check_report.py`.** It only scans the main page, so check the dashboard page by hand for `http` references (fonts, Plotly fallback URL on line 8).
5. Optionally theme it to match `css/style.css` (the dashboard is dark, the report is light).

Effort: about 1–2 hours, mostly vendoring Plotly, running publish, and offline testing in Firefox. No new analysis code is needed.
