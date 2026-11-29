"""
dashboard.py (live Pareto-front viewer in the browser)

    python dashboard.py                      then open http://localhost:8050
    python dashboard.py --port 8060 --dir some/folder --config config.py --no-browser
    python dashboard.py --show-beam          also list the beam-model results files

Only Abaqus pipeline results files are listed by default (beam-model files are shown only
when there are no others). Designs outside the current VARIABLES bounds (e.g. from before
the bounds were changed) are hidden unless "outside bounds" is ticked.

Start it in a second terminal while run.py is running (or any time afterwards). It reads the
evaluations_*.jsonl results files, scores them with the settings in config.py and shows:
  - every design, on any two axes you pick (objectives, other results or design variables)
  - the current 2-D front for those axes, and the designs on the full Pareto front
  - the design parameters and every result of a design when you click it
  - a slider / play button that replays how the front developed
New designs appear by themselves every few seconds. Nothing is ever simulated here.
Uses only the Python standard library (Plotly is loaded in the browser).
"""
import argparse
import json
import os
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from monitor_data import config_meta, load_config, load_rows, results_files

HERE = os.path.dirname(os.path.abspath(__file__))


class State:
    def __init__(self, folder, config_path, show_beam=False):
        self.show_beam = show_beam
        self.folder = os.path.abspath(folder)
        self.config_path = os.path.abspath(config_path)
        self.lock = threading.Lock()
        self.render_lock = threading.Lock()
        self.cache = {}       # file name -> (version, payload)

    def files(self):
        return [os.path.basename(f) for f in results_files(self.folder, include_beam=self.show_beam)]

    def data(self, name, client_version):
        files = self.files()
        if not files:
            return {"files": [], "rows": [], "version": None,
                    "message": f"No evaluations_*.jsonl in {self.folder} yet. Start run.py."}
        if name not in files:
            name = files[0]                       # newest file by default
        path = os.path.join(self.folder, name)
        stat = os.stat(path)
        # the settings file is part of the version: editing config.py re-scores everything
        cfg_stat = os.stat(self.config_path)
        version = f"{stat.st_mtime_ns}-{stat.st_size}-{cfg_stat.st_mtime_ns}"
        if version == client_version:
            return {"unchanged": True, "version": version, "file": name, "files": files}
        with self.lock:
            cached = self.cache.get(name)
            if cached and cached[0] == version:
                payload = cached[1]
            else:
                cfg = load_config(self.config_path)
                rows, info = load_rows(cfg, path)
                payload = {"rows": rows, "info": info, "meta": config_meta(cfg)}
                self.cache[name] = (version, payload)
        return dict(payload, version=version, file=name, files=files)

    def render(self, design_text, view):
        """PNG bytes of a design's render, from renders/ or made now in a separate process
        (render_design.py, both views at once, a few seconds). Raises ValueError with the
        reason when there is nothing to render."""
        import subprocess
        import sys
        from render_design import VIEWS, fillet_radius_from_source, render_path
        if view not in VIEWS:
            raise ValueError(f"unknown view {view!r}")
        cfg = load_config(self.config_path)
        raw = json.loads(design_text)
        design = {}
        for v in cfg.VARIABLES:                       # only known names, only numbers
            value = float(raw[v["name"]])
            design[v["name"]] = int(value) if value.is_integer() and float(v["step"]).is_integer() else value
        fillet = fillet_radius_from_source(cfg, self.config_path)
        path = render_path(design, view, fillet) if fillet is not None else None
        if not (path and os.path.exists(path)):
            with self.render_lock:                    # one render at a time
                if not (path and os.path.exists(path)):
                    result = subprocess.run(
                        [sys.executable, os.path.join(HERE, "render_design.py"), "--config", self.config_path,
                         "--design", json.dumps(design)],
                        cwd=HERE, capture_output=True, text=True, timeout=300)
                    if result.returncode != 0:
                        lines = (result.stdout + result.stderr).strip().splitlines()
                        reason = next((l for l in lines if l.startswith("NOT RENDERED")), lines[-1] if lines else "")
                        raise ValueError(reason.replace("NOT RENDERED: ", "") or "render failed")
                    path = json.loads(result.stdout.strip().splitlines()[-1])[view]
        with open(path, "rb") as file:
            return file.read()


def make_handler(state):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass                                  # keep the terminal quiet

        def send(self, code, body, content_type):
            data = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            url = urlparse(self.path)
            query = parse_qs(url.query)
            if url.path in ("/", "/index.html"):
                with open(os.path.join(HERE, "dashboard.html"), encoding="utf-8") as f:
                    self.send(200, f.read(), "text/html; charset=utf-8")
            elif url.path == "/api/data":
                try:
                    result = state.data(query.get("file", [""])[0], query.get("version", [""])[0])
                    self.send(200, json.dumps(result), "application/json")
                except Exception as error:      # show the problem in the page, keep serving
                    self.send(500, json.dumps({"error": f"{type(error).__name__}: {error}"}),
                              "application/json")
            elif url.path == "/api/render":
                try:
                    png = state.render(query.get("design", ["{}"])[0], query.get("view", ["ring"])[0])
                    self.send(200, png, "image/png")
                except Exception as error:      # the page shows the reason under the image box
                    self.send(422, f"{error}", "text/plain; charset=utf-8")
            else:
                self.send(404, "not found", "text/plain")

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", default=HERE, help="folder with the evaluations_*.jsonl files")
    parser.add_argument("--config", default=os.path.join(HERE, "config.py"))
    parser.add_argument("--port", type=int, default=8050)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--show-beam", action="store_true",
                        help="also list beam-model results files (hidden by default when Abaqus files exist)")
    args = parser.parse_args()

    state = State(args.dir, args.config, show_beam=args.show_beam)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(state))
    url = f"http://localhost:{args.port}"
    print(f"Dashboard: {url}   (results folder: {state.folder})   Ctrl+C to stop")
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
