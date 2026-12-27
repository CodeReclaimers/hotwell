# HANDOFF — hotwell 0.6.0

Release 0.6.0 (2026-12-27, tag `v0.6.0`): optional reboiler and steam-driven feed pump,
new random futures and new events for a running simulator, and range checks on the steam
properties. Public at <https://github.com/CodeReclaimers/hotwell> (MIT),
installed from GitHub tags only:
`pip install "hotwell @ git+https://github.com/CodeReclaimers/hotwell@v0.6.0"`.

This file is the current state. History lives elsewhere:
- `CHANGELOG.md` lists every change per milestone (M0–M7) and starts with upgrade notes.
- `progress-*.md` holds per-commit logs with verbatim evidence and rejected alternatives.
- Earlier HANDOFFs are in git: `git show v0.3.0:HANDOFF.md`, and the 0.4.0
  milestone-by-milestone diary at `git show 3e381c3:HANDOFF.md`.

## 0.6.0 (2026-12-27)

- **The standard plant is unchanged:** same trajectories and hashes as 0.5.0, and a 0.5.0
  configuration file still works.
- **Optional, off by default:** reboiler for heating steam (manual 10), steam-driven FP-2
  (manual 11).
- **`Simulator.reseed_future`** and **`Simulator.insert_events`**, asked for by the
  benchmark work.
- **Steam properties** refuse values outside their range.
- Plan as written beforehand: `PLAN-0.6.md`. Deferred to 0.7: a feed heater, which needs a
  turbine with an extraction.

## 0.5.0 (2026-12-24)

CHANGELOG 0.5.0 lists every change and starts with upgrade notes. In short:

- **Every 0.4.1 trajectory and hash stops reproducing, and a 0.4.1 configuration
  file is refused.**
- **Drum (Åström–Bell):** the steam residence time follows the steam flow through
  the surface, so the drum holds more water at low load, as a real one does. Its level
  transmitters read the collapsed level.
- **Hotwell:** 16 m², a spill valve beside the makeup valve, and a mid-band start.
- **Tanks** can no longer run below empty or above full.
- **The furnace trips on a dead bus. The governor and the speed trips have their own
  transmitters.**
- **Optional, off by default:** economizer, solar field, battery.

## 0.4.1 (2026-11-29, Alan: "Go ahead with all 3 fixes")

Found through a benchmark-generation crash; the diagnosis is in CHANGELOG 0.4.1 and
`progress-20261129.md`. Three fixes:

1. **Envelope guard.** An integration exception, or an accepted state outside the
   models' physical envelope, ends the run at the last valid state
   (`Observation.envelope_exit`). It never silently continues, and never raises
   out of `step()` on that step.
2. **The safety valve acts on process drum pressure** (`channel: process`).
3. **The drum-level LOLO/HIHI trips read a protection transmitter** that
   instrument faults don't reach (`channel: protection`).

Hash evidence: with only fix 2 reverted, all six goldens equal 0.4.0, so fixes 1
and 3 are bit-identical on them. Fix 2 re-pins the two `cp1_trip_unrecovered`
entries.

## Status summary

All 0.4.0 milestones are complete: M0, M1, M2, M3, M4, M4b, M5, M5b, M6, M7.

- **One physics change (M2):** turbine work depends on drum and condenser pressure, and
  there is a low-vacuum trip. Every 0.3.0 trajectory, hash and session log stops
  reproducing.
- **One control retune (M4b):** the AB drum + three-element level trim. AB + 3E
  hashes changed again; two_state + 1E did not.
- **Everything else is hash-neutral at defaults:**
  - named rng streams;
  - sensor noise and sensor fault kinds;
  - load ramps and load noise;
  - hidden plant faults;
  - makeup system;
  - procedures and the background operator;
  - action recorder;
  - manual.

  M5b grew the observation contract: 4 instruments appended, so the observation
  goldens were re-pinned while the state goldens stayed unchanged.

Consumers:
- **hotwell-panel** moved to 0.5.0 on 2026-12-27 (its own HANDOFF is the authority). It does
  not know the 0.6.0 equipment. The notes under "Notes for the panel phase" were written for
  the move from 0.3.0.
- **hotwell-bench** pins a hotwell tag. Moving from 0.5.0 to 0.6.0 changes no
  standard-plant trajectory; from an older pin every item has to be generated again.

## How to run

```bash
uv venv .venv && uv pip install -e '.[dev]'
.venv/bin/python -m pytest                 # default gate (excludes the slow set)
.venv/bin/python -m pytest -m slow -s      # 24-h quiet days, ring-downs, M5b G2
.venv/bin/python scripts/run_tests.py      # either set, in parallel: add -m slow for the slow set
.venv/bin/python -m ruff check .
.venv/bin/python scripts/gen_manual.py --check   # manual's generated blocks are current
```

| Script | Produces |
|---|---|
| `scripts/steady_state.py` | design-point table + turbine sensitivities |
| `scripts/run_scenario.py <name> --events [--fidelity two_state_1e\|astrom_bell_3e] [--csv] [--plots DIR]` | casualty timelines, audits |
| `scripts/golden_hashes.py [SRC]` | the six golden runs, computed independently |
| `scripts/quiet_day.py [--fidelity …] [--operator closed-loop\|fixed] [--seed N]` | 24-h acceptance day |
| `scripts/fault_detectability.py [--fidelity …] [--workers N]` | oracle-twin detectability sweep |
| `scripts/solar_day.py day\|loss` | 24 h with solar field and battery, with plan and plot options; loss of the battery at several powers |
| `scripts/cold_day.py` | a cold day with the reboiler, in 4 h parts |
| `scripts/reboiler_sizing.py`, `scripts/steam_pump_sizing.py` | sizing sums made for `PLAN-0.6.md`, before the parts were built |
| `scripts/solar_battery_sizing.py` | sizing of the solar field and battery |
| `scripts/speed_protection.py`, `scripts/drum_level_reads.py` | transmitter comparisons |
| `scripts/level_mode_ringdown.py` | AB + 3E slow level-mode ring-down (M4b) |
| `scripts/gen_manual.py [--check]` | manual GENERATED blocks |
| `scripts/gen_steam_props.py`, `scripts/audit_steam_props.py` | property fits; IAPWS-97 audit (optional `iapws`) |

Use the project venv. The system Python's matplotlib is broken against numpy 2.x on
this machine.

## Test results

Release run, 2026-12-27, in a new environment with the 0.6.0 package installed
(numpy 2.5.5, scipy 1.18.1; the tests import the source tree, and the installed files
were compared with it: identical):

- Default set: `610 passed of 610 collected in 194.9 s wall, 1122.8 s of tests`.
- Slow set: `51 passed of 51 collected in 694.6 s wall, 4071.4 s of tests`.
- **The tables below were measured for 0.5.0 and hold for 0.6.0.** Run again for 0.6.0 and
  compared with the saved 0.5.0 output: design point, the six golden runs, the three
  scenarios, detectability sweep and quiet days, each in both drum models. Only wall times
  differ.
- Economizer, solar field and battery, all combinations in both drum models: same hashes
  from the 0.5.0 and the 0.6.0 source (12 runs of 300 s).
- `scripts/level_mode_ringdown.py`: ζ over the half cycle 0.434 (AB + 3E, late/first
  0.017) and 0.458 (two_state + 3E, late/first 0.038).
- `gen_manual.py --check` exit 0. ruff: 35 findings, none new in this release.

Evidence below is the tests' own printout (`pytest -s`) for 0.5.0.

| Test | Status | Evidence (0.5.0) |
|---|---|---|
| T1 property anchors | pass | Tsat(8 MPa) 295.06 °C, Tsat(0.15 MPa) 111.37 °C, h_g(8 MPa) 2758.1 kJ/kg |
| T2 steady state | pass | scaled ‖ẏ‖_max 2.037e-15 1/s at init. Worst 600 s drift 0.0000 % of span (gate 1 %) |
| T3 mass audit | pass | 0.000000 % of 36.86 t over 600 s |
| T4 energy audit | pass | residual −0.0000 MW |
| T5 determinism | pass | six golden runs reproduce state + observation hashes and step counts (`tests/test_golden_hashes.py`) |
| T6 droop | pass | ΔP_e 6.364 MW; Δf −0.3200 Hz vs analytic −0.3182 Hz → 100.6 % (gate ±5 %) |
| T7 casualty (unrecovered) | pass | FP1_SUCTION at +92.95 s (window 45–120 s); MFT via DRUM_LVL_LOLO; first-out CP1_TRIP:overload |
| T8 casualty (recovered) | pass | zero trips; levels at +300 s: drum +1.0 mm, DA +0.002 m, HW +0.069 m (starts at +0.070) |
| T9 inverse response | pass | AB swell +6.0 mm on the load step; two_state −0.0 mm (monotone) |
| T10 sensor fault | pass | bias → underfeed; −350 mm bias → DRUM LEVEL LOW alarm, no LOLO trip (0.4.1: the trip reads the protection transmitter) |
| T11 performance | pass | 1 h simulated in 10.8 s wall (333× real time; budget 60 s) |
| T12 action validation | pass | rejections recorded with reasons, no raise |

0.4.0 gates (all in the default gate unless marked slow):
- golden hashes (M0);
- rng stream pins plus the numpy-version gate (M1);
- turbine/Clapeyron consistency and COND_P_HIHI (M2);
- sensor pipeline statistics and I2 through a feed-pump trip (M3);
- load ramps, load noise and the droop ratio (M4);
- quiet days and the AB/two_state ring-downs (M4/M4b, slow);
- fault signatures, audit closure and zero-magnitude identity (M5);
- makeup gates G1–G7 (M5b; G2 slow);
- procedures, runner and recorder replay identity (M6);
- manual sync, seven checks (M7);
- `__version__` equals the installed metadata (release).

## Achieved casualty timings vs targets

`scripts/run_scenario.py cp1_trip_unrecovered --events --fidelity <f>` (CP-1 overload
trip at t = 300 s). First activation, seconds after the trip:

| Event | two_state + 1E | AB + 3E | Target |
|---|---|---|---|
| DRUM_P_HI | +19.30 | +91.35 | — |
| DA_LO | +23.15 | +22.05 | — |
| **FP1_SUCTION trip** | **+92.95** | **+79.40** | **45–120 s** ✓ |
| HOTWELL_HI | +94.60 | +94.60 | — |
| FP2_SUCTION | +97.15 | — | — |
| SAFETY_VALVE (lifts; cycles in two_state) | +97.55 | +99.85 | believable (D16) |
| DRUM_LVL_LO | +112.20 | +106.55 | — |
| **DRUM_LVL_LOLO → MFT → plant dead** | **+127.15** | **+117.80** | required ✓ |

- First-out, two_state: CP1_TRIP:overload → FP1_SUCTION → FP1_TRIP:FP1_SUCTION →
  FP2_SUCTION → DRUM_LVL_LOLO.
- First-out, AB: the same without FP2_SUCTION.
- Safety-valve relief: 888.9 kg (two_state), 930.4 kg (AB).
- AB no longer reaches the high-level trip: the level transmitters read the
  collapsed level, which falls when feed is lost.
- The dead plant's end-of-run energy residual (−32.49 % / −19.77 %) is the known
  transient behaviour of a steady-state diagnostic, not an audit failure.
- Phase-1 analysis, not re-derived for 0.4.0: the DA buffer consumes most (≈85 s at
  0.1.0) of the time to first trip, as the phase-1 plan intended.

`cp1_trip_recovered` (CP-2 started +12 s): zero alarm transitions in both fidelities.
Mass drift 0.0000 %. Energy residual −0.042 % (two_state) / −0.001 % (AB) of firing.

`load_step`: zero alarm transitions in both fidelities. Δf and swell are in T6/T9 above.
The step is **+6.83 MW** (non-vital demand 47.17 → 54 MW; see Known issues).

## Reference design point, achieved values

`scripts/steady_state.py` (60 MW commanded). Measured for 0.5.0:

| Quantity | Plan | Achieved | Note |
|---|---|---|---|
| Electrical output | 60 MW | 60.000 MW | |
| Drum pressure | 8.0 MPa | 8.0000 MPa | Tsat 295.06 °C |
| Turbine steam flow | ≈77 kg/s | 76.923 kg/s | |
| Pegging (aux) steam | — | 10.198 kg/s | D5 |
| Feedwater flow | — | 87.121 kg/s | = steam + pegging |
| Firing heat (effective) | ≈180 MW | **199.592 MW** | plan's formula omits DA heating; D5 |
| Condenser duty | — | 139.592 MW | 7.000 kPa at rated |
| Energy closure | <2 % | 0.0000 % | |
| fw valve / throttle / firing / DA LCV | — | 0.5528 / 0.8500 / 0.8009 / 0.5981 | |
| NPSH margin FP1 / CP1 | — | 2.70 m / 1.07 m | CP trip at 0.25 m (M5b) |
| Total water inventory | — | 36.86 t | two_state; AB 60.5 t (0.4.1: 27.81 and 51.5, smaller hotwell) |

| Turbine (M2) | Value |
|---|---|
| eta_t (derived) | 0.799126 |
| w at design (8.0000 MPa → 7.0000 kPa) | 780.000 kJ/kg |
| ∂w/∂p_cond | −11.026 J/kg/Pa = **−1.414 %/kPa** = −4.787 %/inHg |
| ∂w/∂p_drum | +4918.579 J/kg/MPa = +0.631 %/MPa |

Sizing-rule compliance: DA working inventory ≈6.9 t ≈ 79 s of
rated feed (rule ≥60 s). Hotwell 0.5 m of level ≈7.9 t ≈ 103 s of condensate (rule
≥45 s; 16 m², sized for the load swing, was 8 m² ≈ 52 s). Drum NWL to LOLO ≈3.47 t ≈ 45 s of steam with feed lost (rule 25–60 s).

## Parameter / tuning decisions and rationale

All values are in `src/hotwell/data/baseline.yaml` unless noted.

- **Drum level PI** kp 3.0, ki 0.05 (Ti 60 s): the valve-to-level plant is an
  integrator; ~20 s closed loop.
- **Three-element trim (AB default)** kp 30 kg/s/m, ki 0.075 (Ti 400 s), ±25 kg/s.
  Retuned in M4b from kp 15 / ki 0.15. Stability criterion: Ti > κ·ρA ≈ 116 s
  (D25).
- **Drum pressure PI** kp 1.8e-7 1/Pa, ki 3e-9 (~12 s): tight enough that losing the
  10.2 kg/s pegging draw on a CP trip peaks at DRUM_P_HI, not the safety valve.
- **DA level PI** kp 1.5, ki 0.025.
- **Hotwell level PI (M5b)** setpoint −0.30 m (the hotwell starts at +0.07 m and
  rides the load swing above it; −0.15 m through 0.4.1), kp 26, ki 0.088
  (13 and 0.044 with the 8 m² hotwell through 0.4.1),
  `anti_windup: conditional`, I = 0 at init (D26). It sits exactly closed in normal
  operation.
- **Governor** pure droop R = 0.05, x_cmd scaled by x_rated = 0.85 (D6).
- **Turbine** `w_design` 780 kJ/kg; eta_t derived so w equals it at the design state
  (D22). k_t = P_rated/(x_rated·w_design·p_drum) keeps droop, rated flow and rated
  power consistent.
- **Firing ceiling** q_fuel_max 280 MW, eta_comb 0.89.
- **FP NPSH_req deliberately flat** (a 9.8 m, b 59.6), so DA drain-down crosses the
  0.5 m trip ≈95 s after condensate loss.
- **Pump curves** shutoff = 1.25 × own rated head. The FP has a 20 % flow margin over
  service; that margin is load-bearing for the load step.
- **Valves** FRV Cv 0.1495 (x ≈ 0.55 at rated); LCV Cv 0.38295 (x ≈ 0.60). Makeup
  valve Cv is derived so wide open passes `makeup.capacity_design` 10 kg/s at design
  vacuum.
- **Makeup source (M5b)** CST at atmospheric, 30 °C, z 5.0 m, unlimited. Vacuum
  drag-in Δp = p_atm + ρgz − p_cond.
- **Protection additions** COND_P_HIHI 18 kPa / 5 s, latching → turbine trip (Q2).
  CP1/CP2_SUCTION NPSH margin < 0.25 m / 5 s, latching → trip that pump.
- **Procedure thresholds (M6)**:
  - NOP-03 trim gain 20 MW/Hz (plant 21.5: monotone convergence), max step 2 MW,
    settle 30 s, deadband 0.02 Hz.
  - NOP-01 parallel-run floor condensate_flow > 20 kg/s, CP NPSH > 0.5 m (D32).

## Decisions taken under ask-vs-decide

D1–D19 are phase 1 (0.1.0); D20 onward are 0.4.0.

- **D1 — property source**: typed-in standard steam-table points (Moran/Shapiro,
  Cengel/Boles tabulations of IAPWS) rather than ad-hoc CoolProp; internal energies
  derived as u = h − p·v. 0.4.0 adds an optional IAPWS-97 audit
  (`scripts/audit_steam_props.py`; M2 result: worst 0.074 %, the 0.3.0 psat table;
  new M2 entries ≤ 0.025 %. Not re-run for the release: `iapws` is not installed in
  this venv).
- **D2 — extra low-range fits** `hf_t(T)`, `rho_f_t(T)`, inverse `tsat_lowp(p)`. M2
  adds `s_f(p)`, `s_g(p)` (derived as s_f + h_fg/T, not typed), `sf_t(T)`, `hg_t(T)`.
- **D3 — temperatures in kelvin** throughout the API.
- **D4 — analytic property derivatives** emitted alongside the fits, FD-verified.
- **D5 — DA pegging steam** closes the energy audit. Firing at rated is 199.6 MW, not
  the reference table's ≈180 MW. Alternative rejected: an unmodelled audit input.
- **D6 — droop law scaled by x_rated** so rated load at f0 sits at exactly 60 Hz.
- **D7 — steady-state root formulation**: loop-equilibrium conditions replace the
  degenerate actuator rows and the dependent hotwell row.
- **D8 — hotwell/DA are fixed-temperature saturated reservoirs** (mass-only).
- **D9 — chest holdup counted in the mass audit.**
- **D10 — turbine trip = breaker opens = bus dead**: pumps trip on bus_dead, and (since
  2026-12-20) so does the furnace (`MFT:bus_dead`): its fuel pump and fans are on the bus.
- **D11 — sensing runs right after RK4**, before the event layer, so protection consumes
  sensed values.
- **D12 — trip slams are instantaneous position jumps** (separate trip valves).
- **D13 — `set_load` scenario event** (M4 adds `ramp_s`).
- **D14 — `trips.reset` semantics**: clears latches whose condition cleared;
  scenario-injected pump trips have no latch.
- **D15 — T6 evaluated against measured ΔP_e**, not the commanded step.
- **D16 — post-feed-loss safety-valve lift accepted as believable.** Alternative
  rejected: a loss-of-feed MFT.
- **D17 — AstromBellDrum parameter provenance**: Astrom & Bell (2000) eq. set and
  P16-G16 parameters scaled by 0.968; implicit values documented in code and locked by
  a design-point test.
- **D18 — single-element level control is unstable with the AB drum + our cold feed**
  (−0.166 m³ of sub-surface steam per sustained kg/s of feed; the level rises when
  feed is cut). *0.4.0 correction:* the AB + three-element pairing chosen here was
  itself unstable, ζ ≈ −0.02 at a ~1890 s period, which the 1800 s window could not
  show. The "aggressive trim" failure (kp 60, ki 1.5) was Ti = 40 s < κρA, an
  integral-time problem, not too much gain. Fixed by D25.
- **D19 — the path-flow solver converges on step size** (|Δq| < 1e-13·q_hi), so outer
  finite differences see a smooth plant function.
- **D20 — two hashes (M0).**
  - The state hash answers "is the physics unchanged".
  - The observation hash answers "is the exported data unchanged". It covers sensed
    values, indications and alarm states including ack (Alan's amendment).
  - Quantization absorbs sub-LSB truth differences: a 1e-7 relative kp change moves
    the state hash but not the observation hash.
- **D21 — numpy is part of the determinism contract (M1).**
  `test_pinned_raw_draws_numpy_version_gate` pins raw PCG64 and `normal()` draws under
  numpy 2.5.1. Determinism scope: seed + scenario + platform + numpy version.
- **D22 — turbine work (M2, Q1).**
  - Definition: w = eta_t·Δh_s(p_drum → p_cond), saturated drum vapour into the wet
    region. eta_t is derived, not typed.
  - Size: −1.414 %/kPa at 7 kPa is the ideal isentropic slope (∂h/∂p|_s = v),
    checked against Clapeyron.
  - It is steeper than large-unit rules of thumb because exhaust and leaving losses
    are not modelled.
  - The plan's −1.1 %/kPa was a 7→12.35 kPa chord.
  - Config key `turbine.w_spec` → `w_design`, because it is no longer the work at
    every state.
- **D23 — fixed draws per step (I2, M3).** Every instrument draws one standard normal
  from its stream every step, whatever its sigma, fault or plant state, so faulted and
  fault-free twins share noise. Cost: +2 % wall with noise off.
- **D24 — config path `loads.noise.<block>`** (plan said `loads.<block>.noise`) because
  `loads:` is flat. OU deviation starts at 0, since a stationary start would be a
  load step at t = 0⁺.
- **D25 — AB + 3E trim retune (M4b).** Reduced model:
  - L = M/ρA − κF, F = PI(−L), κ ≈ 8.6 mm per kg/s, ρA ≈ 13.5 t/m.
  - Unstable iff Ti = kp/ki < κ·ρA ≈ 116 s; the old tuning had Ti 100 s.
  - Predictions vs measurement (M4b runs of `scripts/level_mode_ringdown.py`, not
    re-run for the release; the slow-set ring-down gates are): predicted ζ −0.028 at
    a 1760 s period, measured
    −0.022 … −0.028 at 1890 s. The predicted threshold at ki 0.15 was kp ≈ 17.3, and
    the ring-down brackets it: kp 16.5 → ζ −0.010, kp 18.5 → +0.011.
  - **Pegging-steam feedforward (approved first) was rejected on evidence**: feeding
    the true pegging flow forward stayed unstable (ζ −0.023 … −0.031). A constant
    offset cannot change a linear mode's stability.
- **D26 — conditional anti-windup on the hotwell loop only (M5b, found by gate G1).**
  Back-calculation absorbed −kp·e while the makeup valve sat closed during a CP
  outage (I ≈ +8) and kicked the valve open with the level above setpoint. The default
  stays `backcalc` for every other loop.
- **D27 — M5b G2 gated on time means over 11000–16000 s** (spec deviation, recorded):
  the loop hunts on the 1 mm level resolution (makeup 0.84–1.18 kg/s around 1.00), a
  quantization limit cycle.
  The window was 6000–11000 s until 2026-12-22; since the hotwell was enlarged to
  16 m² the makeup valve opens just before 6000 s and that window held its overshoot.
- **D28 — procedure design (M6).**
  - Step kinds do / hold / trim / ack_active; contingencies via goto.
  - Fixed 5 s reaction by default, lognormal from the `operator` stream when
    `reaction_sigma > 0`.
  - `alarm.ack` one per tick, because there is one key per action dict.
  - No casualty response.
- **D29 — manual provenance cites `path::Symbol`, not `file:line` (M7).** Lines rot on
  every edit; symbols are checked mechanically by the sync test.
- **D30 — manual tables name protection actions in operator words** ("trip CP-1"),
  because `trip_pump` is also a fault-event name, which the answer-key hygiene check
  forbids.
- **D31 — `hotwell.units` keeps pump currents in amperes** (the panel shows % rated).
  The constants are otherwise copied from the panel's `displayunits.py`. There are two
  copies until the panel migrates.
- **D32 — absolute flow thresholds in procedures must hold at minimum load (M6).**
  NOP-01's `condensate_flow > 50 kg/s` aborted a correct swap at the 36 MW trough
  (47.2 kg/s). It is now a 20 kg/s floor; the DA level and CP NPSH margins carry the
  real check.

## Known issues / rough edges

- **`load_step` has been a +6.83 MW step since 0.3.0, not the original +6 MW.**
  Kept as is and re-documented (Alan, 2026-11-07), so no golden hash moves.
  - Mechanism: init gives the blocks `load_mw − station_service` (non-vital 47.17 MW,
    vital 11.79 MW), and the scenario sets an absolute non-vital `p0` of 54 MW.
  - Measured ΔP_e is 6.362 MW. T6 compares against measured ΔP_e (D15).
  - The scenario comment, test docstrings and script descriptions were corrected
    after the 0.4.0 tag. The other absolute 54 MW events from a 60 MW init
    (`level_mode_ringdown.py`, `test_m5_faults.py`) are the same +6.83 MW step.
  - T9 is a different mechanism (governor load reference 54 → 60 MW) and is a true
    +6 MW step.
- **Any PI that sits at a limit for long periods has the D26 exposure** under the
  default back-calculation anti-windup.
- **Governor and hotwell loops dither on sensor resolution**: ±0.05 MW from the 0.01 Hz
  frequency LSB, and makeup 0.84–1.18 kg/s from the 1 mm level LSB. This is an honest
  quantization limit cycle.
- **Steady-state init station-service offset: removed.** Through 0.4.1 a fixed-point
  loop around the root solve stopped within 1 kW, leaving the solved state
  +1.0e-4 kg/s / +80 W off the exact design flow. The block power is now an unknown
  of one joint solve (mismatch < 1e-6 W), and init succeeds at every load 25-70 MW
  (`tests/test_init_robustness.py`).
- **Not modelled** (also manual chapter 08):
  - throttling loss across the governor valve;
  - exhaust and leaving losses;
  - blowdown;
  - carryover;
  - DA pressure dynamics;
  - post-trip heat loss: the dead plant's drum sits near 8.3–8.4 MPa;
  - cold startup.
- **The `v0.3.0` tag's tree has no LICENSE file** (the MIT license commit came after
  it). `v0.4.0` does.

## For future investigation

Recorded 2026-11-29 (0.4.1), not pursued:

- **Safety-valve capacity versus post-turbine-trip boil-off.**
  - `c_sv` passes about 92 kg/s at 8.6 MPa, documented as at least 1.2 × rated
    steam.
  - A turbine trip drops the bus, so every pump stops and feed is lost. Firing
    holds (there is no MFT on a turbine trip), and with no subcooled feed to
    heat, 80 % firing boils off about 140 kg/s.
  - Pressure then rises to about 10.8 MPa (+25 %) with the valve open, until
    LOLO trips MFT.
  - Seen in benchmark runs with healthy pressure sensors, and in `test_041`'s
    stuck-transmitter case.
  - Options: size the valve for maximum evaporation; add a boiler trip on
    turbine trip, as many units without steam bypass have; or both.
  - Update 2026-12-22: the turbine-trip case is gone, the furnace now trips with
    the dead bus. What remains is firing with too little feed. Case: pressure
    transmitter stuck, non-vital load lost, bus alive. With normal feed the valve
    holds about 8.6 MPa at 36, 60 and 66 MW (two_state). Once the feed pumps trip
    on low suction the drum reaches 10.3 MPa (60 MW) or 10.5 MPa (66 MW) before
    LOLO. In astrom_bell feed follows the reduced turbine steam flow
    (the steam meter does not see the relief flow) and the pressure creeps to 8.7 or 8.9 MPa. At 36 MW the valve holds in both models.
    `test_041` uses 36 MW.
  - Decision (Alan, 2026-12-22): leave as a recorded limitation. For reference,
    boiling off maximum firing (249 MW) with no feed is about 178 kg/s at
    8.6 MPa, roughly twice what the valve passes.
- **Drum-level transmitters read the collapsed level** (Alan, 2026-12-22;
  `sensors.drum_level_reads: collapsed`, `froth` restores the earlier behaviour).
  Known simplifications: the reading is the water volume over the drum area, with
  no correction for density away from 8 MPa and no steam-column weight. A config
  without the key reads froth (Alan confirmed, 2026-12-22; documented in README,
  manual 02 and `baseline.yaml`).
- **Governor and speed protection have their own speed transmitters** (Alan,
  2026-12-22; review item V11). UF_SHED, UF_TRIP and OVERSPEED are on `channel:
  protection`; the governor reads the same fault-free value
  (`ControlSystem.update(sensed, f_pickup, dt)`). Only runs with a `frequency`
  instrument fault change. `scripts/speed_protection.py` compares the wirings:
  stuck instrument and loss of the non-vital load at 60 MW gave 121 Hz with no
  trip; now the rotor behaves as with a healthy instrument.
  - A `frequency` instrument fault now reaches the plant only through the
    operator (NOP-03 trims to the reading). For the benchmark that makes it a
    milder fault than before.
  - Governor pickup and trip transmitter share one value and cannot fail.
  - There is no envelope limit on rotor speed.
- **Other trips still read the panel instrument**, so one transmitter fault can
  blind them or cause a spurious trip: the four NPSH trips and COND_P_HIHI. The `channel` mechanism covers them with a YAML change
  each. Each such change alters runs with a fault on that instrument.
- **Optional solar field and battery** (Alan, 2026-12-24; off in the standard plant).
  Design, sizes and limits: `docs/design/solar-battery-stage1.md`; operation: manual 09.
  - What they add is listed apart from the standard plant, so its hashes do not change:
    `sensors.OPTIONAL_INSTRUMENTS` (`observation_spec(cfg)` gives a plant's full list),
    `actions.OPTIONAL_ACTIONS`, the `optional:` part of `protection.yaml`,
    `data/procedures/optional/`, `units.OPTIONAL_INSTRUMENT_UNITS`,
    `faults.OPTIONAL_FAULTS`. `Simulator.options` names what a plant has;
    `load_protection_table` and `load_procedures` take it as `options`.
  - Streams: `sensor.sunlight`, `solar_power`, `bus_load`, `battery_power`,
    `battery_charge` 1028-1032; `solar.cloud` 2002.
  - `mw_out` is the generator output. With the option on it differs from the load,
    which is `bus_load`; a scenario's `load_mw` is the load on the bus.
  - Losing the battery while it discharges more than about 12 MW sheds load.
  - Not built: the battery carrying the bus after a turbine trip (stage 2).
- **Optional reboiler** (Alan, 2026-12-26; off in the standard plant; released in 0.6.0).
  Design, sizes, limits and measured behaviour: `docs/design/reboiler.md`; operation:
  manual 10; a cold day in 4 h parts: `scripts/cold_day.py`.
  - Same registration as the solar field and battery, under the option `reboiler`.
  - Streams `sensor.outdoor_temp` ... `sensor.reboiler_drain_pos` 1033-1040.
  - `steam_flow` stays the turbine alone; the reboiler's main steam is
    `reboiler_steam_flow`. `Aux.q_heat` is the heat leaving to the customer.
  - The heat limiter works on *sensed* drum pressure, so a fault on that instrument can cut
    the heat or keep it on. The two reboiler trips have their own transmitters.
  - A tube leak loses plant water; the only signs are drain valve position, hotwell level
    and makeup, because the customer's water purity is not modelled.
- **Optional steam-driven FP-2** (Alan, 2026-12-26; off in the standard plant; released in
  0.6.0). Design, sizes and the blackout results: `docs/design/steam-pump.md`; operation:
  manual 11.
  - Option `steam_pump`. Streams `sensor.fp2_speed`, `fp2_steam_flow`, `fp2_valve_pos`
    1041-1043.
  - `fp2_current` stays zero; `steam_flow` stays the turbine alone.
  - A blackout with FP-2 running does not end the run: `plant_dead` waits until it stops.
    With FP-2 at rest the run ends at once, as in the standard plant.
  - Not built, by decision: automatic start when FP-1 trips.
- **A master fuel trip does not trip the turbine** (review item V06b). The
  turbine keeps running on the steam stored in the drum until one of its own
  trips acts. Many real units trip the turbine as well. Here that would open the
  generator breaker, drop the bus and stop every pump, so each fuel trip would
  become a full blackout.
  - Decision (Alan, 2026-12-24): leave it for now. Revisit when the plant gets a
    backup power source, such as a supplementary diesel generator or a battery
    with an inverter.
- **Steam property ranges.** Three families: 3-12 MPa (drum), 30-150 C and 4.2-476 kPa
  (condenser, deaerator), and 0.1-2.0 MPa (`*_mid`, for the reboiler). All raise `ValueError`
  outside their range (Alan, 2026-12-27). `Simulator.step` catches it and ends the run at the
  last valid state, with the function and value as the reason; so a run now also ends when
  an intermediate stage of a step leaves the range. No family covers 2.0 to 3.0 MPa.
- **The envelope guard is a backstop.** A run that ends on it is a modelling gap
  (no carryover, dry-out or solid-drum physics), not a plant event. Consumers
  should treat it as an unusable run.

Recorded on Alan's direction (2026-11-07); deliberately not pursued in 0.4.0.

- **T2 steady-state drift (0.3.0 to 0.4.1): gone.** It was 0.0283 % over 600 s. Since
  the start became one joint solve (`e25bcc5`) it is 0.0000 %. How the old start
  produced it was never traced.

## Questions for Alan

None open for the core. 

## Notes for the panel phase

Written when the panel ran 0.3.0; it has been on 0.5.0 since 2026-12-27. From there, 0.6.0
needs no change unless the panel is to show the new equipment.

- **Replays:** 0.3.0 session logs will not replay (physics changed in 0.4.0 and 0.5.0). Re-measure
  the casualty pins from the table above; the AB column is the panel default.
- **Annunciator:** 22 windows (was 19): `COND_P_HIHI` (legend `COND PRESS / HIGH
  HIGH`), `CP1_SUCTION`, `CP2_SUCTION`.
- **Gauges:** +4 (`makeup_flow`, `makeup_valve_pos`, `cp1_npsh_margin`,
  `cp2_npsh_margin`); `OBSERVATION_SPEC` is 28 instruments, appended (0.5.0 adds `spill_flow`, `spill_valve_pos`).
- **Optional equipment:** the panel knows nothing of the solar field and battery (five
  gauges, two lamps, a battery station, three windows); take the lists from
  `observation_spec(cfg)` and `Simulator.options`. The same goes for the 0.6.0 reboiler and
  steam-driven FP-2.
- **Mimic:** a makeup valve and a spill valve with a CST terminal.
- **Controller stations:** two hotwell-level loop stations (`loop.hotwell_level.mode`,
  `makeup_valve.manual_cmd`; `loop.hotwell_spill.mode`, `spill_valve.manual_cmd`).
- **Adopt** `hotwell.units` (one conversion table) and `hotwell.recorder` (replaces
  `sessionlog.py`).
- **Pin:** bump the dependency pin to `@v0.6.0`. The README no longer suggests
  `-e ../hotwell`.

Standing contract notes from phase 1, all still true:
- Alarm transitions are not in the fired-action list. Diff `Observation.alarms` step
  over step, as `run_scenario.py` does.
- First-out entries include free-form labels (`CP1_TRIP:overload`) that are not table
  ids.
- `step()` applies scenario events before submitted actions. `hotwell.recorder`
  encodes that order.
- Frequency range is 50–70 Hz so the 66 Hz overspeed is observable.
- Historian `query()` is strip-chart-shaped (20 Hz trailing 10 min, 1 Hz beyond).
- `drum.model` and `control.drum_level.three_element` are fidelity switches. AB +
  single-element is a casualty-inducing configuration (D18).

## Notes for the bench phase

**Repo and pinning.**
- hotwell-bench pins a hotwell tag plus an exact numpy pin (D21).
- Released item sets record the hotwell commit, the numpy version and per-item state
  and observation hashes.
- hotwell is public; the bench's secrecy rests on held-out seeds and the answer key.

**Stream IDs** (`hotwell.rng.STREAM_IDS`, append-only, pinned in `tests/test_rng.py`;
`SeedSequence([seed, id])`):

| Stream | ID |
|---|---|
| `sensor.<instrument>`, in `OBSERVATION_SPEC` order (drum_pressure … fp2_npsh_margin) | 1000–1021 |
| `sensor.makeup_flow`, `sensor.makeup_valve_pos`, `sensor.cp1_npsh_margin`, `sensor.cp2_npsh_margin` | 1022–1025 |
| `sensor.spill_flow`, `sensor.spill_valve_pos` | 1026, 1027 |
| `sensor.sunlight`, `solar_power`, `bus_load`, `battery_power`, `battery_charge` (optional equipment) | 1028–1032 |
| `load.vital`, `load.nonvital` | 2000, 2001 |
| `sensor.outdoor_temp`, `reboiler_steam_flow`, `reboiler_tube_pressure`, `reboiler_level`, `heating_pressure`, `heating_flow`, `reboiler_valve_pos`, `reboiler_drain_pos` (optional equipment) | 1033–1040 |
| `sensor.fp2_speed`, `fp2_steam_flow`, `fp2_valve_pos` (optional equipment) | 1041–1043 |
| `solar.cloud` | 2002 |
| `operator` (ProcedureRunner reaction delays) | 3000 |
| `local.drum_glass`, `local.hotwell_glass`, `local.da_glass` | 4000–4002 |

The bench should draw its own item parameters from its own seed tree, never from
these.

**Different random futures of one run** (`Simulator.reseed_future(salt)`, 2026-12-27):
- Every stream continues from `SeedSequence([seed, id, 7001, salt])`; 7001
  (`rng.RESEED_TAG`) must never become a stream ID.
- Use it on the simulator, not on `StreamBank` alone: sensor noise is drawn 4096 steps
  (204.8 s) ahead, and the method drops that block.
- Kept: plant state, the noise values of the moment, a running procedure's delay already
  drawn. The last call wins.
- Copying a simulator needs the hashlib memo shown in `tests/test_reseed.py` (`snap`).
- `Simulator.insert_events(events)` adds events after the branch point, checked as at load.
  Not checked, there or at load: the targets of `trip_pump` and `inhibit_start`, and the
  `value` of `set_air_ingress`; a wrong one fails when the event fires.
- Not built: a public snapshot, recording a reseeded run.

**What a dump may contain** (I5):
- `Observation` values (28 instruments), indications, and alarms;
- or historian signals minus `hotwell.historian.TRUTH_SIGNALS` = {`m_leak`, `m_peg`,
  `m_relief`, `p_mech`, `q_fire`}.

`INDICATION_SIGNALS` = {`alarm_count`, `breaker_closed`, `cp1_mode`, `cp2_mode`,
`fp1_mode`, `fp2_mode`, `mft`, `nonvital_connected`, `plant_dead`, `safety_open`,
`turbine_trip`}. Two quirks:
- `safety_open` ≡ indication `safety_valve_open`;
- `<pump>_mode` separates *starting* from *stopped*, which the lamps don't.

Noise is a config (plant) property: set it through the config dict, not the scenario.

**Fault catalog** (`hotwell.faults`, scenario events; factors exactly 1.0 = healthy):

| Event | Targets | Parameter |
|---|---|---|
| `pump_degrade` | cp1 cp2 fp1 fp2 | head_factor |
| `valve_degrade` | frv lcv makeup_valve | cv_factor |
| `actuator_stuck` | fw_valve throttle firing da_lcv makeup_valve | optional t_end |
| `actuator_slow` | fw_valve throttle firing | rate_factor |
| `firing_degrade` | — | eta_factor |
| `condenser_fouling` | — | slope_factor |
| `tube_leak` | — | m_dot_design [kg/s] |
| `solar_degrade` (needs `solar`) | — | output_factor |
| `battery_power_loss` (needs `battery`) | — | power_factor |
| `battery_capacity_loss` (needs `battery`) | — | capacity_factor |
| `reboiler_fouling` (needs `reboiler`) | — | ua_factor |
| `reboiler_drain_restriction` (needs `reboiler`) | — | cv_factor |
| `reboiler_tube_leak` (needs `reboiler`) | — | m_dot_design [kg/s] |
| `heat_demand_change` (needs `reboiler`) | — | demand_factor |
| `actuator_stuck` on `reboiler_valve` (needs `reboiler`) | reboiler_valve | optional t_end |
| `steam_pump_wear` (needs `steam_pump`) | — | eta_factor |
| `actuator_stuck` on `fp2_valve` (needs `steam_pump`) | fp2_valve | optional t_end |

All of these take an optional `ramp_s`. `trip_battery`, `trip_reboiler` and `cloud`
are events for the optional equipment; a plant without it refuses these and the faults
marked "needs". Sensor faults (`sensor_fault`) come in five
kinds: `stuck`, `bias`, `drift` (`rate`, `max_bias`), `lag` (`tau_s`) and
`noise_increase` (`factor`).

**Detectability sweep** (`scripts/fault_detectability.py`, re-run for 0.5.0, standard plant):
- Setup: constant 60 MW, the quiet-day noise preset, seed 42, step onset at 300 s,
  1 h window.
- Detected = the faulted − fault-free twin difference exceeds max(3σ, 2 LSB) for
  10 consecutive 1 Hz samples.
- It is an **optimistic oracle bound** (no model sees the twin) and covers steps only.
  Ramped onsets are unswept.
- Delay after onset, two_state + 1E | AB + 3E:

```
fault, magnitude              2S+1E delay, first instr. | AB+3E delay, first instr.
pump_degrade fp1 0.995           6 s  fp1_current       |    2 s  fw_valve_pos
pump_degrade fp1 0.99            1 s  feed_flow         |    2 s  fw_valve_pos
pump_degrade fp1 0.98            1 s  feed_flow         |    1 s  fp1_current
pump_degrade fp1 0.97            1 s  feed_flow         |    1 s  fp1_current
pump_degrade cp1 0.99           29 s  da_lcv_pos        |   30 s  da_lcv_pos
pump_degrade cp1 0.98            1 s  condensate_flow   |    1 s  condensate_flow
pump_degrade cp1 0.95            1 s  condensate_flow   |    1 s  condensate_flow
pump_degrade cp1 0.9             1 s  condensate_flow   |    1 s  condensate_flow
valve_degrade frv 0.99        n/d                       | n/d
valve_degrade frv 0.98          43 s  fw_valve_pos      |    2 s  fw_valve_pos
valve_degrade frv 0.95           1 s  feed_flow         |    1 s  fw_valve_pos
valve_degrade frv 0.9            1 s  feed_flow         |    1 s  fw_valve_pos
valve_degrade lcv 0.99        n/d                       | n/d
valve_degrade lcv 0.98          35 s  da_lcv_pos        |   30 s  da_lcv_pos
valve_degrade lcv 0.95           1 s  condensate_flow   |    1 s  condensate_flow
valve_degrade lcv 0.9            1 s  condensate_flow   |    1 s  condensate_flow
firing_degrade 0.998          n/d                       | n/d
firing_degrade 0.995          n/d                       | n/d
firing_degrade 0.99             15 s  drum_pressure     |   95 s  firing_rate
firing_degrade 0.98              7 s  drum_pressure     |   42 s  firing_rate
condenser_fouling 1.05        n/d                       | n/d
condenser_fouling 1.1         n/d                       | n/d
condenser_fouling 1.25           1 s  cond_pressure     |    1 s  cond_pressure
condenser_fouling 1.5            1 s  cond_pressure     |    1 s  cond_pressure
tube_leak 0.1                  897 s  hotwell_level     | 1118 s  hotwell_level
tube_leak 0.3                  293 s  hotwell_level     |  607 s  hotwell_level
tube_leak 1.0                   40 s  fw_valve_pos      |  162 s  drum_level
tube_leak 3.0                   13 s  fw_valve_pos      |   48 s  drum_level
actuator_stuck fw_valve        449 s  da_lcv_pos        |    5 s  fw_valve_pos
actuator_stuck throttle          6 s  frequency         |    6 s  frequency
actuator_stuck firing           26 s  drum_pressure     |  128 s  fw_valve_pos
actuator_stuck da_lcv           23 s  da_lcv_pos        |   37 s  da_lcv_pos
actuator_slow (fw_valve, throttle, firing; 0.5, 0.2, 0.05): n/d in both
```

Readings for item design:
1. **actuator_slow is undetectable at constant load** at every factor. It needs a
   transient: a ramp or a background operation.
2. **A stuck FRV takes 449 s under 1E but 5 s under 3E.** The 3E loop dithers the
   valve on feed-flow noise, so a stuck valve shows as the dither stopping.
3. A degraded pump is visible only while it runs: swapping off a degraded FP-1
   restores the FRV position (0.5528 → 0.6519 → 0.5534; M5 test). Background swaps
   are diagnostic.
4. FP-1 head loss and FRV Cv loss both open the FRV. FP-1 current and a later swap
   separate them, and only sometimes: a confusion pair.
5. Many 1 s detections are the step transient itself.
6. A small leak shows first as the hotwell trend; larger ones through the feed side.

**Control instability as a fault class.** Ti = κ·ρA ≈ 116 s (D25) is a designable
stability boundary for the AB + 3E trim. An injected mis-tune, or phase lag in the loop
(a sensor `lag` on drum_level or feed_flow), should produce a growing ~30 min
oscillation at a predictable rate against a stable baseline. Not built or swept.

**Quiet-day statistics** (`scripts/quiet_day.py`, closed-loop operator, seed 42, 0.5.0):

| | two_state + 1E | AB + 3E |
|---|---|---|
| result | PASS | PASS |
| wall for 24 h | 304.2 s (284×) | 331.0 s (261×) |
| trips / rejected actions | none / 0 | none / 0 |
| mass audit drift | +0.00000 % | +0.00000 % |
| alarm transitions | 0 | 0 |
| makeup valve max command | 0.0 | 0.0 |
| NOP-01 (CP swap) / NOP-02 (FP swap) | completed 06:00:05–06:03:36 / 18:00:35–18:04:07 | same |
| sensed frequency [Hz] | 59.80 @ 18.02 h … 60.16 @ 3.50 h | 59.85 @ 10.83 h … 60.15 @ 3.50 h |
| sensed drum level [mm] | −38 @ 18.05 h … +55 @ 18.02 h | −36 @ 10.65 h … +31 @ 4.12 h |
| sensed drum pressure [MPa] | 7.56 @ 18.02 h … **8.38 @ 18.04 h** | 7.90 @ 10.32 h … 8.10 @ 3.23 h |
| sensed DA level [m] | −0.127 … +0.126 (both at the FP swap) | −0.014 … +0.013 |
| sensed hotwell level [m] | +0.043 … +0.091 | −0.093 @ 4.12 h … +0.092 |
| sensed condenser pressure [kPa] | 6.10 @ 8.08 h … 7.25 @ 0.77 h | same |
| sensed FP-1 NPSH margin min [m] | 2.55 | 2.55 |
| sensed MW out | 34.6 … 61.1 | 34.6 … 61.1 |
| state hash | `07d64cf2…` | `174b496f…` |

What these extrema show:
- **In two_state + 1E the 18:00 feed-pump swap is the day's largest transient**:
  drum pressure 7.56 → 8.38 MPa within ~1 min, against DRUM_P_HI at 8.40 MPa / 2 s.
  That is a 2-LSB margin, so another seed may alarm during a routine swap. Under
  AB + 3E the swap does not reach the day's extrema. Not investigated. The bench
  plan proposes AB + 3E items.
- **Clamped instruments read biased near their floor.** `makeup_flow` has σ 0.05 kg/s,
  is clamped at 0 and has 0.1 kg/s resolution, so a true zero reads up to 0.2 kg/s. A
  model may read that as makeup in use; it is noise.
- NOP-03 completed 287/287 in both. Trims that needed moves: 116 (two_state) and 112
  (AB) in the M6 run (0.4.0); not recounted since.

The noise preset (`QUIET_DAY_SENSOR_NOISE`, `QUIET_DAY_LOAD_NOISE`) is **provisional**:
plausible orders of magnitude, not calibrated instrument data. The bench owns item
noise levels.

**The manual is an ablation knob** (with / without). Its abnormal procedures are
symptom-based, and `test_manual_sync.py` forbids fault-event names in it.

## Release history (summary; full detail in CHANGELOG)

- **0.6.0 (2026-12-27)** — optional reboiler and steam-driven feed pump; `reseed_future`
  and `insert_events`; range checks on steam properties.
- **0.5.0 (2026-12-24)** — drum, hotwell and tank physics; separate speed
  transmitters; gauge glasses; optional economizer, solar field and battery.
- **0.4.1 (2026-11-29)** — envelope guard, safety valve on process pressure,
  drum-level trips on a protection transmitter (section "0.4.1" above).
- **0.4.0 (2026-11-07)** — benchmark-readiness core.
- **0.3.0 (2026-08-29)** — station-service pump motor loads on the islanded bus.
  Scenario `load_mw` stays the commanded gross output. Station service at 60 MW is
  1040.7 kW. FP-2 start +0.33 MW on the meter; CP-2 start +23 kW, below the meter's
  0.1 MW resolution.
- **0.2.0 (2026-07-26)** — panel precursor, no physics change:
  - manual trip actions `trips.manual_mft` / `trips.manual_turbine` (same code path
    as protection);
  - annunciator `label:` legends;
  - package-data migration to `src/hotwell/data/`.

  Testing note worth keeping: under an editable install a chdir test proves nothing,
  so `tests/test_packaging.py` asserts that resources resolve inside the installed
  package.
- **0.1.0 (2026-07-26)** — phase 1:
  - core simulator;
  - AB drum and three-element control;
  - T1–T12.
