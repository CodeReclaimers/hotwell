# hotwell

Headless reduced-order simulation core for a small (60 MW, fictional) saturated-steam
power plant — phase 1 of a browser-based plant simulator with a 1970s-style control
panel and an AI operator-assistance agent. This package is the physics/control/protection
library only: no server, no UI, no agent.

- Fixed-step classical RK4 at 20 Hz; slow storage as ODE states, pressure/flow network
  solved algebraically inside the derivative.
- Deterministic: seed + scenario ⇒ bit-identical trajectories.
- SI units internally (Pa, kg, kg/s, J, K, W, rad/s).
- Contracts for the later phases: observation spec, action schema, scenario files,
  data-driven protection tables (`src/hotwell/data/protection.yaml`).

## Install

hotwell is distributed from GitHub only (not PyPI). Pin a tag:

```bash
pip install "hotwell @ git+https://github.com/CodeReclaimers/hotwell@v0.4.1"
```

## Install (development)

```bash
uv venv .venv
uv pip install -e '.[dev]'
```

Runtime dependencies are numpy, scipy, pyyaml only. matplotlib is a dev dependency used
by `scripts/` and is never imported by the package.

## Test

```bash
.venv/bin/python -m pytest
.venv/bin/python -m ruff check .
```

`scripts/run_tests.py` runs the same tests as several pytest processes at once (add
`-m slow` for the slow set). It needs nothing beyond the dev dependencies.

## Configuration

`load_config()` returns the standard plant, `src/hotwell/data/baseline.yaml`; every
setting is there, most with a comment. `load_config(path)` reads a complete file of your own
instead: nothing is filled in from the standard one, so start from a copy.

One setting has a fallback that differs from the standard plant.
`sensors.drum_level_reads` chooses what the drum-level transmitters measure:
`collapsed` (the water alone; standard) or `froth` (bubbles included). A file without
the key gets `froth`, the behaviour before the setting existed. See chapter 02 of the
[operating manual](docs/manual/00-index.md).

## Run a scenario

```bash
.venv/bin/python scripts/run_scenario.py cp1_trip_unrecovered --plots out/
```

## Regenerate steam property fits

```bash
.venv/bin/python scripts/gen_steam_props.py
```

Provenance and accuracy report are embedded in the generated
`src/hotwell/steam_properties.py`.

See `PLAN-sim-core.md` for the full phase-1 specification and `HANDOFF.md` for current
status, achieved design-point values, and open questions.

## License

MIT. See [LICENSE](LICENSE).
