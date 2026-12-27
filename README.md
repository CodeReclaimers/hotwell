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
pip install "hotwell @ git+https://github.com/CodeReclaimers/hotwell@v0.6.0"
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

Optional equipment is off in the standard plant and has its own section:

- `economizer`: heats the feedwater with part of the furnace heat.
- `solar`: a 24 MW solar field on the bus, so the generator carries the load minus the
  solar power. It adds three instruments (`sunlight`, `solar_power`, `bus_load`) and two
  operator actions (`solar.limit_mw`, `solar.connect`). `random_clouds.depth` above 0
  adds random clouds; a `cloud` scenario event adds a scripted one. `mw_out` stays the
  generator output, and a scenario's `load_mw` is the load on the bus.
  `hotwell.sensors.observation_spec(cfg)` gives the instrument list for a configuration.
- `battery`: a 20 MW, 80 MWh battery on the bus; needs the `solar` section on. In auto it
  holds the generator at `battery.gen_target_mw`; with `loop.battery.mode` in manual the
  operator sets `battery.power_mw` (+ = discharging). The governor still controls
  frequency, so move `governor.load_ref_mw` along with the target. It adds the
  instruments `battery_power` and `battery_charge`. `scripts/solar_day.py day` runs 24 h
  with both.
- `reboiler`: up to 10 MW of heating steam for buildings, made with main steam. The demand
  follows the outdoor temperature (`reboiler.t_outdoor`, or `daily_outdoor` in a
  scenario: hours and °C). Heat is cut before electricity when drum pressure falls. It adds
  eight instruments, six actions, six alarm windows and procedure NOP-06; see
  [chapter 10](docs/manual/10-reboiler.md). `scripts/cold_day.py` runs a cold day.
- `steam_pump`: FP-2 driven by a small steam turbine instead of a motor, so it keeps running
  when the bus is dead. The operator starts it and sets its speed (`fp2.speed`). It adds
  three instruments, three actions and two trips; see
  [chapter 11](docs/manual/11-steam-driven-feed-pump.md).

A scenario can set the clock and a load that follows it:

```yaml
init: {start_hour: 6.0}      # default 0 = midnight
daily_load: [[0, 46], [4, 40], [6, 42], [9, 56], [16, 56], [18.5, 66], [21, 66], [24, 46]]
events:
  - {t: 3600, type: cloud, depth: 0.6, ramp_s: 60, duration_s: 900}
```

## Try several random futures of one run

`Simulator.reseed_future(salt)` gives a running simulator new random draws from the next
step on. Copy the run, give each copy its own salt, and compare. The copy needs one hint,
because Python cannot deep-copy hash objects:

```python
import copy

for salt in range(10):
    c = copy.deepcopy(sim, {id(h): h.copy() for h in (sim._hash, sim._obs_hash)})
    c.reseed_future(salt)
    c.run(c.t + 600.0)
```

`Simulator.insert_events` adds events to a run in progress, for example a fault placed
after the copy was made:

```python
from hotwell.scenario import ScenarioEvent

c.insert_events([ScenarioEvent(c.t + 60.0, "condenser_fouling", {"slope_factor": 1.5})])
```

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
