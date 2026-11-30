"""
render_design.py (pictures of designs, made with VCAD's off-screen renderer)

Two views per design, saved once in renders/ and reused (the dashboard shows them):
  ring     the whole flexure from above
  spring   a close-up of one spring from above

    python render_design.py --design "{\"n_springs\": 18, \"n_beams\": 7, \"beam_thickness\": 0.3, \"beam_arc_length\": 10, \"connector_thickness\": 0.5}"
    python render_design.py --pareto                       every Pareto design of the newest Abaqus results file
    python render_design.py --pareto --sheet front.png     ... plus one contact sheet image for slides

The dashboard calls this script in its own process for each design you click, so a
rendering problem can never stop the dashboard. A render takes a few seconds; designs that
break a geometry rule have no geometry and are not rendered.
"""
import argparse
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RENDER_DIR = os.path.join(HERE, "renders")
VIEWS = ("ring", "spring")
SIZE = 700          # pixels (square)


def import_geometry_generator(cfg, config_path):
    repo = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(config_path)),
                                        cfg.PIPELINE.get("repo_folder", "..")))
    if repo not in sys.path:
        sys.path.insert(0, repo)
    import geometry_generator
    return geometry_generator


def fillet_radius_from_source(cfg, config_path):
    """FILLET_RADIUS read from geometry_generator.py without importing it (the dashboard uses
    this to find cached images without loading VCAD). None if it cannot be found."""
    import re
    repo = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(config_path)),
                                        cfg.PIPELINE.get("repo_folder", "..")))
    try:
        text = open(os.path.join(repo, "geometry_generator.py"), encoding="utf-8").read()
    except OSError:
        return None
    match = re.search(r"^FILLET_RADIUS\s*=\s*([0-9.eE+-]+)", text, flags=re.M)
    return float(match.group(1)) if match else None


def render_path(design, view, fillet_radius):
    """File name from the design values (and the fillet radius, which changes the geometry)."""
    name = (f"{design['n_springs']}s_{design['n_beams']}b_t{design['beam_thickness']}_"
            f"a{design['beam_arc_length']}_c{design['connector_thickness']}_r{fillet_radius}_{view}.png")
    return os.path.join(RENDER_DIR, name)


def camera(view, design, cfg):
    """Top view looking down the axis, parallel projection, framed on the ring or one spring."""
    fixed = cfg.FIXED
    if view == "ring":
        center, half = (0.0, 0.0), fixed["r_outer_face_mm"] + 2.5      # outer ring OD 45 mm
    else:
        # the single-spring seed is bisected by +X and includes ~1 mm of each fixed ring
        r_in, r_out = fixed["r_inner_face_mm"] - 0.5, fixed["r_outer_face_mm"] + 0.5
        margin_deg = math.degrees(1.0 / fixed["r_inner_face_mm"])
        half_angle = math.radians(design["beam_arc_length"] / 2 + margin_deg)
        center = ((r_in + r_out) / 2, 0.0)
        half = max((r_out - r_in) / 2, r_out * math.sin(half_angle)) + 0.4
    return {"camera_position": (center[0], center[1], 80.0), "camera_focal_point": (center[0], center[1], 0.0),
            "camera_view_up": (0, 1, 0), "camera_parallel_projection": True, "camera_parallel_scale": half,
            "transparent_background": True, "quality": "high"}


def render(design, cfg, config_path, views=VIEWS, size=SIZE, force=False, log=print):
    """Render the views of one design that are not cached yet. Returns {view: path}."""
    margins = cfg.geometry_check(design, cfg.FIXED)
    broken = [rule for rule, room in margins.items() if room < 0]
    if broken:
        raise ValueError("cannot be built (" + ", ".join(broken) + "), so there is nothing to render")
    gg = import_geometry_generator(cfg, config_path)
    fillet = getattr(gg, "FILLET_RADIUS", 0)
    paths = {view: render_path(design, view, fillet) for view in views}
    todo = [view for view in views if force or not os.path.exists(paths[view])]
    if not todo:
        return paths
    import pyvcad_rendering as viz
    os.makedirs(RENDER_DIR, exist_ok=True)
    args = (int(design["n_beams"]), float(design["beam_thickness"]), int(design["n_springs"]),
            float(design["beam_arc_length"]), float(design["connector_thickness"]))
    for view in todo:
        root = gg.generate_geometry(*args, seed_only=(view == "spring"))
        if root is None:
            raise ValueError("geometry_generator rejected this design")
        temporary = paths[view] + ".part.png"           # never leave a half-written image
        viz.render_image(root, temporary, settings=camera(view, design, cfg), width=size, height=size)
        os.replace(temporary, paths[view])
        log(f"rendered {os.path.basename(paths[view])}")
    return paths


def contact_sheet(items, out, columns=6):
    """One image with the ring renders of several designs and their parameters (for slides)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.image as mpimg
    import matplotlib.pyplot as plt
    rows = math.ceil(len(items) / columns)
    fig, axes = plt.subplots(rows, columns, figsize=(columns * 2.6, rows * 3.0), squeeze=False)
    for ax in axes.flat:
        ax.axis("off")
    for ax, (path, title) in zip(axes.flat, items):
        ax.imshow(mpimg.imread(path))
        ax.set_title(title, fontsize=7)
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    print(f"contact sheet: {os.path.abspath(out)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=os.path.join(HERE, "config.py"))
    parser.add_argument("--design", help="design as JSON")
    parser.add_argument("--view", choices=VIEWS, action="append", help="only these views (default: both)")
    parser.add_argument("--pareto", action="store_true", help="render every Pareto design of a results file")
    parser.add_argument("--file", help="results file for --pareto (default: newest Abaqus file)")
    parser.add_argument("--sheet", help="with --pareto: also save a contact sheet image here")
    parser.add_argument("--force", action="store_true", help="render again even if cached")
    args = parser.parse_args()

    from monitor_data import load_config, load_rows, pareto_mask, results_files
    cfg = load_config(args.config)
    views = tuple(args.view) if args.view else VIEWS

    if args.design:
        try:
            paths = render(json.loads(args.design), cfg, args.config, views, force=args.force)
        except ValueError as error:
            print(f"NOT RENDERED: {error}")
            sys.exit(2)
        print(json.dumps(paths))
        return

    if args.pareto:
        path = args.file or (results_files(HERE, include_beam=False) or [None])[0]
        if not path:
            raise SystemExit("No results file found.")
        rows, _ = load_rows(cfg, path if os.path.isabs(path) else os.path.join(HERE, path))
        feasible = [r for r in rows if r["feasible"] and r["on_grid"] and r["F"] and None not in r["F"]]
        front = [r for r, keep in zip(feasible, pareto_mask([r["F"] for r in feasible])) if keep] if feasible else []
        print(f"{len(front)} Pareto designs in {os.path.basename(path)}")
        sheet = []
        for r in front:
            paths = render(r["design"], cfg, args.config, views, force=args.force)
            d, m = r["design"], r["metrics"]
            title = (f"#{r['index']}  {d['n_springs']} springs x {d['n_beams']} beams\n"
                     f"t={d['beam_thickness']} arc={d['beam_arc_length']} c={d['connector_thickness']}\n"
                     + "  ".join(f"{o['name']}={m.get(o['key'], float('nan')):.3g}" for o in cfg.OBJECTIVES))
            if "ring" in paths:
                sheet.append((paths["ring"], title))
        if args.sheet and sheet:
            contact_sheet(sheet, args.sheet)
        return
    parser.print_help()


if __name__ == "__main__":
    main()
