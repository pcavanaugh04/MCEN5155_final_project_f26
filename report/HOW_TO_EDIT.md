# How to edit your report webpage (beginner guide)

## What's in this folder

```
AMDS_Final_Report/
├── main_project_web_page.html   ← THE REPORT. This is the only file you edit.
├── css/style.css                ← the look (colors, fonts). No need to touch it.
├── js/page.js                   ← sidebar highlighting + "Copy" buttons. No need to touch it.
├── images/                      ← put PNG/JPG/GIF/SVG figures here
├── videos/                      ← put MP4 videos here
├── code/                        ← put your code here
├── presentation/                ← put your slides here (PDF and/or PPTX)
├── check_report.py              ← run before submitting to catch broken links
└── HOW_TO_EDIT.md               ← this guide
```

The assignment requires the main page to be named exactly `main_project_web_page.html`
and the whole folder zipped, opening in **Firefox with no internet**. This template
loads nothing from the internet, so it will meet that rule as long as you keep using relative paths.

## 1. Set up your editor (5 minutes)

1. Install **VS Code** (free). Open the whole `AMDS_Final_Report` folder (*File → Open Folder*).
2. Open `main_project_web_page.html` in VS Code **and** in Firefox (drag the file into a Firefox window).
3. Edit and save in VS Code (Ctrl/Cmd+S), then press F5 in Firefox to see the change.
   *(Optional: the "Live Server" VS Code extension refreshes automatically.)*

## 2. Fill in the text

Text **without** brackets was drafted from the team's code (config.py, flexure_pipeline.py, scoring.py,
algorithms.py, the optimization README). Read it and correct anything that has changed. Every placeholder
figure names the script that produces the real one (e.g. `animate_pareto.py`, `render_design.py`,
`results/<run>/pareto_front.png`). `images/pipeline_flowchart.svg` is a finished diagram you can keep.


Search (Ctrl/Cmd+F) for `[` and replace every `[bracketed placeholder]` with your content.
Text lives between tags. Change the words and leave the `<p>` and `</p>` around them in place:

```html
<p>[What is the real-world problem?]</p>          ← before
<p>Bike riders waste energy because ...</p>        ← after
```

Common tags you'll use:

| You want | Write |
|---|---|
| Paragraph | `<p>Text</p>` |
| **Bold** / *italic* | `<strong>bold</strong>` / `<em>italic</em>` |
| Subscript / superscript | `x<sub>e</sub>`, `x<sup>p</sup>` |
| Bullet list | `<ul><li>one</li><li>two</li></ul>` |
| Numbered list | `<ol><li>one</li><li>two</li></ol>` |
| Link | `<a href="code/main.m">our main script</a>` |
| Inline code | `<code>topopt.m</code>` |
| Special characters | `&amp;` for &, `&lt;` for <, `&gt;` for > |

## 3. Add an image

1. Save the figure into `images/`, e.g. `images/stress_optimized.png`.
   *Tip: use lowercase names with no spaces (`stress_optimized.png`, not `Stress Plot FINAL(2).PNG`).*
2. Copy an existing `<figure>` block and change `src`, `alt`, and the caption:

```html
<figure class="wide">
  <img src="images/stress_optimized.png" alt="Von Mises stress in optimized bracket">
  <figcaption><strong>Figure 6.</strong> Stress in the optimized bracket under 500 N.</figcaption>
</figure>
```

Layout options for the `<figure>`: `class="wide"` (full width), `class="float-right"`
(text wraps around it), or put two figures inside `<div class="grid-2"> ... </div>` for side by side.

**Export MATLAB plots** at good resolution: `exportgraphics(gcf, 'images/convergence.png', 'Resolution', 200)`.

## 4. Add a video (or GIF)

Firefox plays **MP4 (H.264)** offline. Save to `videos/` and copy the video block:

```html
<figure class="wide">
  <video controls muted loop playsinline preload="metadata">
    <source src="videos/my_optimization.mp4" type="video/mp4">
  </video>
  <figcaption><strong>Video 2.</strong> Design evolving over 80 iterations.</figcaption>
</figure>
```

- **MATLAB animation → MP4:** use `VideoWriter('videos/evolution.mp4', 'MPEG-4')` with `writeVideo` each iteration.
- **Converting other formats / shrinking file size:** `ffmpeg -i input.mov -vcodec libx264 -pix_fmt yuv420p -crf 26 -an videos/output.mp4`
- **GIFs** work like images: `<img src="videos/print.gif" alt="...">`.
- Keep each video under about 20 MB so the zip stays manageable.

## 5. Write equations

The page uses **MathML**, which Firefox renders natively with no internet (MathJax, by contrast,
normally downloads from the web, which breaks the offline rule). The fastest way to get MathML:

1. Write the equation in LaTeX as usual, e.g. `\min_{x} \; c(x) = U^T K U`
2. Paste it into the converter at **temml.org** (or ask me to convert it).
3. Paste the resulting `<math>...</math>` inside a `<div class="equation"> ... </div>` block.

Simple inline math can just use HTML: `<em>c</em>(<strong>x</strong>) = <strong>U</strong><sup>T</sup><strong>KU</strong>`.

## 6. Add your code and slides

- Put code files into `code/`. Either link the folder (`<a href="code/">`) or zip it and link
  the zip (`<a href="code/our_code.zip">`). A GitHub link is a nice extra but **not** a substitute;
  the code must be inside the zip.
- Export slides to **PDF** as `presentation/final_presentation.pdf` (opens in any browser), and also include
  the `.pptx` if it has embedded videos. If you use different file names, update the links.
- The **How to Reproduce** section is required (most past reports skipped it). Write it so a classmate
  could run it with no help, or record a short screen-capture walkthrough and embed it as a video.

## 7. Before you submit

1. Delete the placeholder files in `images/` and `videos/` once you've replaced them.
2. Run the checker from inside this folder: `python3 check_report.py` (fix every ERROR).
3. Zip the **folder** (right-click → Compress / Send to → Compressed folder).
4. **Test it as required:** copy the zip to a *different* computer, turn Wi-Fi **off**, unzip,
   and open `main_project_web_page.html` in **Firefox**. Click every link and play every video.

## Common problems

| Symptom | Cause / fix |
|---|---|
| Image shows as a broken icon | Wrong path or file name. Capitalization matters (`Plot.PNG` ≠ `plot.png`). |
| Works on my laptop, broken elsewhere | You used an absolute path like `C:\Users\...`. Use `images/name.png`. |
| Video won't play | Not H.264 MP4. Re-encode with the ffmpeg command above. |
| Page layout suddenly broken | A tag isn't closed (e.g. missing `</div>`). Undo your last edit, or let VS Code highlight the mismatch. |
| Equation shows as raw text | Something outside `<math>...</math>`, or a typo in a tag. |
