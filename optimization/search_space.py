"""
search_space.py (the variables the genetic algorithms actually search)

DesignGrid (scoring.py) is the real design grid: n_springs = 3, 6, ..., beam_thickness = 0.3,
0.5, ... Most combinations on it cannot be built, because some limits depend on other
variables (arc length <= 360 / n_springs - 5 deg, connector <= 2 x beam thickness, ...).

RelativeSpace keeps whole-number positions for the algorithms, but for the variables in
config.RELATIVE_VARIABLES a position means a FRACTION of the range the variable may take
given the variables before it (config.allowed_range). Position 0 is the smallest allowed grid
value and the top position is the largest, so almost every position decodes to a design that
passes the geometry check. Decoded designs are always real grid designs.

Both classes have the same interface used by the algorithms: names, lower, upper,
to_design(positions); RelativeSpace also has to_positions(design) for warm starts.
"""
import math

import numpy as np


class RelativeSpace:
    def __init__(self, grid, relative, allowed_range, fixed):
        self.grid = grid
        self.names = grid.names
        self.relative = [name in relative for name in grid.names]
        self.allowed_range = allowed_range
        self.fixed = fixed
        self.lower = grid.lower.copy()
        self.upper = grid.upper.copy()     # same resolution as the grid: one position per grid step

    def _grid_span(self, k, design):
        """First and last grid position of variable k allowed by the variables before it.
        Returns (lo, hi); hi < lo means no grid value is allowed."""
        v = self.grid.variables[k]
        limits = self.allowed_range(v["name"], design, self.fixed)
        lo, hi = 0, self.grid.n_steps[k]
        if limits:
            low, high = limits
            if low is not None:
                lo = max(lo, math.ceil((low - v["low"]) / v["step"] - 1e-9))
            if high is not None:
                hi = min(hi, math.floor((high - v["low"]) / v["step"] + 1e-9))
        return lo, hi

    def to_design(self, positions):
        design = {}
        for k, name in enumerate(self.names):
            position = int(round(positions[k]))
            if self.relative[k]:
                lo, hi = self._grid_span(k, design)
                if hi <= lo:
                    # one allowed value, or none (then the geometry check rejects the design)
                    position = min(lo, self.grid.n_steps[k])
                else:
                    fraction = position / self.grid.n_steps[k]
                    position = lo + int(round(fraction * (hi - lo)))
            design[name] = self.grid.value_at(k, position)
        return design

    def to_positions(self, design):
        """Inverse of to_design (exact for designs inside the allowed ranges)."""
        positions = []
        partial = {}
        for k, name in enumerate(self.names):
            grid_position = self.grid.position_of(k, design[name])
            if self.relative[k]:
                lo, hi = self._grid_span(k, partial)
                if hi <= lo:
                    position = 0
                else:
                    fraction = (min(max(grid_position, lo), hi) - lo) / (hi - lo)
                    position = int(round(fraction * self.grid.n_steps[k]))
            else:
                position = grid_position
            positions.append(position)
            partial[name] = design[name]
        return np.array(positions, dtype=int)


def make_search_space(cfg, grid):
    """RelativeSpace if config.py lists RELATIVE_VARIABLES, otherwise the plain grid."""
    relative = getattr(cfg, "RELATIVE_VARIABLES", [])
    if not relative or not hasattr(cfg, "allowed_range"):
        return grid
    unknown = [name for name in relative if name not in grid.names]
    if unknown:
        raise ValueError(f"RELATIVE_VARIABLES has unknown names {unknown}")
    return RelativeSpace(grid, relative, cfg.allowed_range, cfg.FIXED)
