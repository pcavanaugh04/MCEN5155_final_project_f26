"""
publish.py (copies the results to a shared folder as a dashboard that opens without Python)

    python publish.py                         publish the newest Abaqus results file now
    python publish.py --results evaluations_pipeline_ab12cd34.jsonl --no-render

With PUBLISH["folder"] set in config.py, run.py does this by itself after every generation
(in a separate process, so the optimization never waits for it) and once more at the end.

The shared folder then holds:
  dashboard.html   the same dashboard; teammates double-click it (a browser and internet for
                   the plotting library are all they need). It reloads data.js every minute.
  data.js          every design, scored with your config.py (the data is inside, because a
                   page opened from a file may not read other files)
  renders/         pictures of the Pareto designs and the current design
  data/            the raw results file and the config.py it was scored with (for anyone who
                   wants to run dashboard.py themselves: python dashboard.py --dir <folder>/data
                   --config <folder>/data/config.py)
Every file is written under a temporary name and then swapped in, so a sync client never
uploads half a file.
"""
import argparse
import json
import os
import shutil
import time

from monitor_data import config_meta, load_config, load_rows, pareto_mask, results_files

HERE = os.path.dirname(os.path.abspath(__file__))


def replace_file(temporary, target, tries=10):
    """os.replace, retried: a sync client can hold the old file open for a moment."""
    for attempt in range(tries):
        try:
            os.replace(temporary, target)
            return
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(1.0)


def write_atomic(path, data):
    temporary = path + ".tmp"
    with open(temporary, "wb") as file:
        file.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    replace_file(temporary, path)


def copy_atomic(source, target):
    temporary = target + ".tmp"
    shutil.copyfile(source, temporary)
    replace_file(temporary, target)


def designs_to_render(rows):
    """The Pareto designs (feasible, on the grid) and the current design."""
    feasible = [r for r in rows if r["feasible"] and r["on_grid"] and r["F"] and None not in r["F"]]
    chosen = [r for r, keep in zip(feasible, pareto_mask([r["F"] for r in feasible])) if keep] if feasible else []
    chosen += [r for r in rows if r["is_reference"] and r["status"] == "ok"]
    return chosen


def publish(cfg, config_path, results_file, folder, render=True, log=print):
    started = time.time()
    folder = os.path.abspath(folder)
    for sub in ("", "renders", "data"):
        os.makedirs(os.path.join(folder, sub), exist_ok=True)

    rows, info = load_rows(cfg, results_file)

    # pictures: render what is missing (cached in optimization/renders), copy into the folder
    pictures = {}
    if render:
        from render_design import render as render_views
        for row in designs_to_render(rows):
            try:
                paths = render_views(row["design"], cfg, config_path, log=lambda *a: None)
            except Exception as error:                 # one picture must not stop the publish
                log(f"  publish: no picture for design #{row['index']}: {error}")
                continue
            entry = {}
            for view, source in paths.items():
                name = os.path.basename(source)
                target = os.path.join(folder, "renders", name)
                if not os.path.exists(target) or os.path.getsize(target) != os.path.getsize(source):
                    copy_atomic(source, target)
                entry[view] = f"renders/{name}"
            pictures[row["key"]] = entry

    payload = {
        "rows": rows, "info": info, "meta": config_meta(cfg),
        "file": os.path.basename(results_file), "files": [os.path.basename(results_file)],
        "version": f"{os.path.getmtime(results_file)}-{len(rows)}-{time.time()}",
        "published": time.strftime("%Y-%m-%d %H:%M:%S"),
        "renders": pictures, "static": True,
    }
    write_atomic(os.path.join(folder, "data.js"),
                 "window.EMBEDDED_DATA = " + json.dumps(payload, separators=(",", ":")) + ";\n")
    copy_atomic(os.path.join(HERE, "dashboard.html"), os.path.join(folder, "dashboard.html"))
    copy_atomic(results_file, os.path.join(folder, "data", os.path.basename(results_file)))
    copy_atomic(config_path, os.path.join(folder, "data", "config.py"))
    log(f"  publish: {len(rows)} designs, {len(pictures)} with pictures -> {folder} "
        f"({time.time() - started:.0f} s)")


class Publisher:
    """Used by run.py: publishes in a separate process after each generation, so the
    optimization never waits (if the last publish is still busy, this one is skipped; the next
    one includes everything anyway), and once more, waiting for it, at the end of the run."""

    def __init__(self, cfg, config_path, results_file, log=print):
        settings = getattr(cfg, "PUBLISH", {}) or {}
        self.folder = settings.get("folder") or ""
        self.render = settings.get("render_pareto", True)
        self.config_path = os.path.abspath(config_path)
        self.results_file = os.path.abspath(results_file)
        self.log = log
        self.process = None

    @property
    def enabled(self):
        return bool(self.folder)

    def command(self):
        import sys
        cmd = [sys.executable, os.path.join(HERE, "publish.py"), "--config", self.config_path,
               "--results", self.results_file, "--folder", self.folder]
        return cmd + ([] if self.render else ["--no-render"])

    def publish_in_background(self):
        import subprocess
        if not self.enabled or not os.path.exists(self.results_file):
            return
        if self.process is not None and self.process.poll() is None:
            return                                     # still busy with the previous generation
        log_file = open(os.path.join(HERE, "publish.log"), "a")
        self.process = subprocess.Popen(self.command(), cwd=HERE, stdout=log_file, stderr=subprocess.STDOUT)

    def finish(self):
        import subprocess
        if not self.enabled or not os.path.exists(self.results_file):
            return
        if self.process is not None:
            self.process.wait()
        self.log("Publishing the final results to the shared folder...")
        result = subprocess.run(self.command(), cwd=HERE, capture_output=True, text=True)
        lines = (result.stdout + result.stderr).strip().splitlines()
        last = lines[-1].split("]  ", 1)[-1] if lines else "  publish: (no output)"   # drop its own time stamp
        self.log(last)


def main():
    import console_log
    console_log.install()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=os.path.join(HERE, "config.py"))
    parser.add_argument("--results", help="results file (default: newest Abaqus results file)")
    parser.add_argument("--folder", help="shared folder (default: PUBLISH['folder'] in config.py)")
    parser.add_argument("--no-render", action="store_true", help="do not make new pictures")
    args = parser.parse_args()
    cfg = load_config(args.config)
    folder = args.folder or (getattr(cfg, "PUBLISH", {}) or {}).get("folder")
    if not folder:
        raise SystemExit("No folder: set PUBLISH['folder'] in config.py or pass --folder.")
    results = args.results or (results_files(HERE, include_beam=False) or [None])[0]
    if not results:
        raise SystemExit("No results file found.")
    if not os.path.isabs(results):
        results = os.path.join(HERE, results)
    publish(cfg, args.config, results, folder, render=not args.no_render)


if __name__ == "__main__":
    main()
