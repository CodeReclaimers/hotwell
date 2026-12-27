# Changelog

## 0.6.0 — 2026-12-27

**Upgrade notes (read first).**

- **Nothing changes for a plant without the new options.** 0.5.0 trajectories, hashes and
  recordings still reproduce, and a 0.5.0 configuration file still works.
- **One exception:** a run that leaves the range of the steam properties now ends there as
  an envelope exit, where 0.5.0 could go on with wrong values.
- The steam property functions raise `ValueError` outside their range. Code that calls them
  directly may need to handle that.
- Random stream IDs 1033 to 1043 are new, and 7001 is reserved.
- Install from `git+https://github.com/CodeReclaimers/hotwell@v0.6.0`.

**Changes.**

- **Steam properties from 0.1 to 2.0 MPa** (`tsat_mid`, `h_f_mid`, `h_g_mid`, `v_f_mid`,
  `v_g_mid`), for the reboiler. A pressure outside the range raises `ValueError`. The existing fits
  and all trajectories are unchanged.
- **Every steam property function now refuses values outside its range** with a
  `ValueError`. Before, the drum and low-pressure fits returned a wrong number: `h_f` at
  0.4 MPa gave 925 kJ/kg, right is 605. Values inside the range are unchanged. A run that
  leaves the range ends there as an envelope exit. No measurable cost in speed.
- **`Simulator.reseed_future(salt)`**: new random draws from the next step on, with the
  past and present kept. Copies of one run with different salts are different futures of
  it. Nothing changes for a run that does not call it. `ActionRecorder` refuses a reseeded
  run, because a recording replays from the scenario's seed.
- **`Simulator.insert_events(events)`**: adds scenario events, later than now, to a
  running simulator, with the same checks as a scenario file. Recordings include them.
- **Optional reboiler** (`reboiler` section, off by default): 10 MW of heating steam made
  with main steam, drains to the deaerator, demand from the outdoor temperature. Heat is
  cut before electricity. The standard plant's trajectories and hashes are unchanged.
  - Eight instruments, six actions, six alarm windows (two of them trip the reboiler),
    procedure NOP-06, manual chapter 10, design note `docs/design/reboiler.md`.
  - Scenario key `daily_outdoor`; events `reboiler_fouling`, `reboiler_drain_restriction`,
    `reboiler_tube_leak`, `heat_demand_change`, `trip_reboiler`, and `actuator_stuck` with
    target `reboiler_valve`. A plant without the reboiler refuses them.
  - Protection action `trip_reboiler`. Audit: water lost to the customer or vented is
    `mass_other_integrated`.
- **Optional steam-driven feed pump** (`steam_pump` section, off by default): FP-2 is
  turned by a small turbine on main steam, exhausting to the deaerator, and keeps running
  when the bus dies. The standard plant's trajectories and hashes are unchanged.
  - Three instruments, three actions, trips `FP2_OVERSPEED` and `FP2_STEAM_LO`, its own
    version of NOP-02, manual chapter 11, design note `docs/design/steam-pump.md`.
  - Events `steam_pump_wear`, and `actuator_stuck` with target `fp2_valve`. A plant
    without the drive refuses them.
  - With the option on, `trips.reset` cannot bring back a dead bus.

## 0.5.0 — 2026-12-24

**Upgrade notes (read first).**

- **Physics change: every 0.4.1 trajectory, hash and session log stops
  reproducing**, in both drum models. All six golden runs are re-pinned.
- **A configuration file written for 0.4.1 is refused.** Start again from this
  version's `baseline.yaml`.
  - `drum.astrom_bell.t_d` and `vsd_nom` are gone; `vsd0` replaces them.
  - The hotwell and deaerator need new keys (tank tops, overflow, suction pipes,
    `condenser.hw_level_init`), and there are new sections `spill` and
    `control.hotwell_spill`.
  - `sensors.drum_level_reads` is not refused when missing: the plant then reads
    `froth`, the old behaviour. Set `collapsed` for the standard one.
- **Contract growth:** `OBSERVATION_SPEC` 26 → 28 instruments (`spill_flow`,
  `spill_valve_pos`, appended); actions `loop.hotwell_spill.mode` and
  `spill_valve.manual_cmd`. The protection table still has 22 conditions.
- **Instruments, actions, alarms and procedures now depend on the configuration**
  when optional equipment is on. `hotwell.sensors.observation_spec(cfg)` gives a
  plant's instruments; the constants stay the list of the standard plant.
- **A `frequency` instrument fault no longer reaches the governor or the speed
  trips**, so it is a milder fault than in 0.4.1.
- **Time is the step count times dt**, not a running sum. Recordings are matched to
  the step.
- Install from `git+https://github.com/CodeReclaimers/hotwell@v0.5.0`.

**Why.** A review of the simulator against the physics of a real plant found that
the detailed (Åström–Bell) drum lost water when load fell, where a real drum gains
it, that vessels could run below empty or above full, and that the hotwell had no
way to reject surplus water. This release fixes those and adds optional equipment.

### Changed — physics of the standard plant

- **Åström–Bell drum, steam under the surface.** The steam's residence time follows
  the steam flow leaving through the water surface, instead of a constant 12 s.
  Drum water at 36 MW is now 2.2 t above that at 60 MW; it was 1.8 t below.
- **Hotwell.** 16 m² instead of 8 m², sized for the load swing. It starts at
  +0.07 m. Makeup opens at −0.30 m (was −0.15 m), and a new **spill valve** sends
  surplus water to the storage tank from +0.30 m.
- **Tanks have a top and a bottom.**
  - Below empty, the water surface stands in the pump suction pipe.
  - The deaerator overflows to the hotwell from +0.8 m, and its level instrument
    reads to +1.0 m, so DA_HI can be reached.
  - Water over the condenser tubes raises condenser pressure; water above the
    bundle leaves through the hood relief.
- **The furnace trips when the bus goes dead** (`MFT:bus_dead`): its fuel pump and
  fans are electric.
- **Steady-state start** is one joint solve. It works at every load from 25 to
  70 MW, and the drift over 600 s at rated load is 0.0000 % (0.0283 % in 0.4.x).

### Changed — instruments and control

- **Drum-level transmitters read the collapsed level**, the water without the
  bubbles, as a pressure-difference transmitter does
  (`sensors.drum_level_reads: collapsed`; `froth` gives the old reading). Only the
  Åström–Bell drum is affected.
- **Separate speed transmitters.** UF_SHED, UF_TRIP and OVERSPEED read their own
  transmitter, and the governor its own pickup. A failed panel instrument no
  longer lets the turbine overspeed without a trip.
- **Hotwell makeup and spill loops** keep their opening point across manual, and
  their integrator is zero while the valve is shut in automatic.

### Added

- **Optional equipment, off in the standard plant:**
  - `economizer`: heats the feedwater with part of the furnace heat.
  - `solar` and `battery`: a 24 MW solar field and a 20 MW / 80 MWh battery beside
    the generator, with an automatic controller and manual control, random and
    scripted clouds, a clock (`init.start_hour`) and a daily load curve
    (`daily_load`). Five instruments, six actions, three alarms (GEN_LO, BATT_LO,
    BATT_HI), four fault events (`solar_degrade`, `battery_power_loss`,
    `battery_capacity_loss`, `trip_battery`), procedure NOP-05 and manual chapter
    09. Design: `docs/design/solar-battery-stage1.md`.
- **Gauge glasses** on the drum, hotwell and deaerator, read on request with
  `Simulator.read_local` (`hotwell.local`).
- `scripts/run_tests.py` runs the tests in parallel; `scripts/solar_day.py`,
  `solar_battery_sizing.py`, `speed_protection.py` and `drum_level_reads.py`
  produce the figures quoted in the documents.

### Faster

- An hour of simulated time takes 10.8 s, against 15.9 s at the 0.4.0 release
  (different days, same machine; `test_m3_casualties.py`).

### Known, not changed (HANDOFF "For future investigation")

- The safety valve is too small if the furnace keeps firing with too little feed.
- A furnace trip does not trip the turbine, because the plant has no backup power.
- The battery cannot carry the bus alone. Losing it at a discharge of 14 MW or more
  can shed the non-vital load.
- The NPSH trips and COND_P_HIHI still read the panel instrument.

## 0.4.1 — 2026-11-29

**Upgrade notes (read first).**

- **Behaviour change for runs that reach the safety valve.** The drum safety
  valve now acts on the process drum pressure (a spring-loaded valve), not on
  the sensed `drum_pressure`. Any run in which the valve would lift changes
  slightly. Of the golden scenarios, the two `cp1_trip_unrecovered` entries are
  re-pinned (8550 → 8554 and 10468 → 10463 steps); the other four are
  unchanged.
- **Behaviour change for runs with a drum-level instrument fault.** The
  `DRUM_LVL_LOLO` and `DRUM_LVL_HIHI` trips read a dedicated protection
  transmitter, which instrument faults do not reach. Runs without a
  `drum_level` instrument fault are bit-identical to 0.4.0 on this account.
- **New run end: model-envelope exit.** A step whose integration raises, or
  whose accepted state is outside the models' physical envelope, ends the run
  at the last valid state. `Observation.envelope_exit` and
  `Simulator.envelope_exit` carry the reason; `run()` stops; a further
  `step()` raises `RuntimeError`. Consumers that step the simulator themselves
  must check `obs.envelope_exit` (it is not `plant_dead`).
- Install from `git+https://github.com/CodeReclaimers/hotwell@v0.4.1`.

**Why.** Benchmark data generation hit `ValueError: math domain error` inside
a step, and the diagnosis found a class of failure rather than one bug:

- Control, the trips and the safety valve all read the same sensed channel,
  so a single faulted drum transmitter (level or pressure) could blind its
  protection.
  - With a faulted level transmitter the level loop can overfeed for hours
    while HIHI, reading the same transmitter, stays quiet.
  - With a frozen pressure transmitter the 0.4.0 safety valve never lifts.
- Nothing checked the models' physical limits. The drum model would then
  integrate through impossible states: far more water than the vessel holds,
  or pressure far above the property fits. Either it ran on silently, or
  later a stage evaluated the steam fits at p ≤ 0 and raised.

`test_041` reproduces both halves on synthetic cases: the level faults, and
the frozen pressure transmitter with the 0.4.0 routing as a control.

### Fixed

- **Envelope guard (`Plant.envelope`, `DrumBoiler.envelope`).** It checks:
  - **Åström–Bell drum:** pressure within the property-fit clamps
    `[p_min, p_max]` (3.2–11.8 MPa), and the drum neither full nor empty
    (0 < V_wd + V_sd < V_d, i.e. level within ±1.0 m at the baseline scale);
  - **two-state drum:** the (p, x) closure is converged and off its clamps;
  - **condenser pressure** within the low-pressure fits (4.2–476 kPa);
  - **every state finite.**

  It is pure: no warm start or other state changes, so it is hash-neutral.
- **Safety valve on process pressure** (`channel: process` in
  `protection.yaml`).
- **Drum-level trips on a protection transmitter** (`channel: protection`).
  `SensorBank` computes, for the `protected` instruments, the fault-free value:
  the same pipeline and the same noise draw minus the fault stages. It draws
  nothing extra (I2), and it equals the sensed value whenever no fault is
  active on the instrument. The `DRUM_LVL_LO`/`HI` alarms stay on the sensed
  value.

### Added

- `Condition.channel` (`sensed` | `protection` | `process`), validated on
  load; `ProtectionEngine.evaluate` / `reset` take an optional `channels` dict.
  Without it every condition reads `sensed`, the 0.4.0 behaviour for direct
  engine use.
- `SensorBank(protected=...)`, `SensorBank.last_protection`.
- `tests/test_041_protection_envelope.py`: protection transmitter equals sensed
  without a fault (2000 noisy steps); bias and stuck level faults trip HIHI on
  the protection transmitter; safety valve lifts with a stuck pressure
  transmitter, with the 0.4.0 routing as control (never lifts, peaks at the
  fit clamp); drum envelope reasons for both models; envelope exit keeps t and
  both hashes; an exception inside a step becomes an exit; `run()` stops.
- The golden-hash test also asserts no envelope exit.

### Changed

- `tests/test_m2_events.py`: `test_t10_protection_acts_on_sensed_not_truth`
  becomes `test_t10_level_trips_read_the_protection_transmitter`. The
  −350 mm bias now gives the DRUM LEVEL LOW alarm and no trip. The new
  `test_t10_sensed_channel_conditions_still_act_on_sensed` shows that
  conditions without a channel still trip on a biased instrument.
- Manual (an ablation knob for the benchmark):
  - chapter 00 "Sensed values" names the two exceptions;
  - chapter 04 explains the **Reads** column; the generated protection table
    gains it, and the generated alarm-response headers gain a **Reads:** field;
  - the DRUM_LVL_LOLO / HIHI / SAFETY_VALVE probable causes and AOP-04 / AOP-07
    describe the new behaviour.

### Known, not changed (HANDOFF "For future investigation")

- Safety-valve capacity: about 92 kg/s at the lift point. After a turbine trip
  the dead bus stops all feed, and 80 % firing boils off more than that, so
  pressure still rises to about 10.8 MPa with the valve open. Benchmark runs
  with healthy sensors show the same.
- Other trips still read the panel instrument: overspeed and underfrequency on
  `frequency`, the NPSH trips, COND_P_HIHI.

### Documentation (no behaviour change; all hashes unchanged)

- `load_step` re-documented as what it has been since 0.3.0: the non-vital
  demand goes 47.17 MW (after station service) → 54 MW, a **+6.83 MW** step
  (ΔP_e settles at +6.36 MW, f 0.32 Hz low). The scenario comments, the T6 and
  drum test docstrings, and the descriptions in `level_mode_ringdown.py`,
  `compare_drums.py`, `test_m5_faults.py` and `baseline.yaml` said +6 MW / +10 %.
- HANDOFF: the T2 steady-state drift that appeared in 0.3.0 (`9464eb2`) is
  recorded under "For future investigation".

## 0.4.0 — 2026-11-07

**Upgrade notes (read first).**

- **Physics change (M2): every 0.3.0 trajectory, state hash and session log
  stops reproducing.** Turbine work now depends on drum and condenser
  pressure, and the new low-vacuum trip `COND_P_HIHI` can fire.
- **AB drum + three-element runs change again (M4b)**: the level trim is
  retuned. two_state + single-element runs are unaffected by M4b.
- **Contract growth:** protection table 19 → 22 conditions (`COND_P_HIHI`,
  `CP1_SUCTION`, `CP2_SUCTION`); `OBSERVATION_SPEC` 22 → 26 instruments
  (appended); new loop `hotwell_level` driving a new makeup valve.
- **Renamed config key:** `turbine.w_spec` → `turbine.w_design`.
- **numpy is part of the determinism contract** (M1, M3); pin it.
- Install from the GitHub tag, `git+https://github.com/CodeReclaimers/hotwell@v0.4.0`;
  hotwell is not on PyPI.

### Added (M0 — no behaviour change)

- `Simulator.observation_hash`: SHA-256 over every observation `step()`
  returns, encoded by the new public `hotwell.sensors.observation_bytes`
  (sensed values as float64 in `OBSERVATION_SPEC` order, then indications in
  sorted-key order as `key=value\0`, then `#`, then each non-clear alarm in
  table order as `id=state\0`, so ack state is covered; `plant_dead`
  excluded). The existing `state_history_hash` is unchanged.
- `tests/test_golden_hashes.py`: state and observation hashes plus step
  counts for the three canonical scenarios × {two_state + single-element,
  astrom_bell + three-element}, pinned from 0.3.0 (`9464eb2`). Every 0.4.0
  milestone except M2 must leave them unchanged.
- `scripts/golden_hashes.py`: regenerates those values independently
  (observation hash computed outside the simulator), optionally against
  another checkout's `src/`.

### Added (M1 — structural, hash-neutral)

- `hotwell.rng`: `StreamBank(seed).stream(name)` returns a cached
  `numpy.random.Generator` seeded by `SeedSequence([seed, STREAM_IDS[name]])`.
  `STREAM_IDS` is a read-only, **append-only** table of 25 literal IDs:
  `sensor.<instrument>` 1000–1021, `load.vital`/`load.nonvital` 2000–2001,
  `operator` 3000. Unknown names raise `KeyError`; negative seeds raise
  `ValueError`.
- `Simulator.streams`: the run's `StreamBank`. Nothing draws from it yet.

### Changed (M1 — determinism scope, documentation only)

- `Simulator.rng` is now documented as unused (kept for 0.3.0 compatibility).
  The phase-1 rule "all randomness from one Generator owned by the simulator"
  becomes "all randomness from the simulator's StreamBank".
- Determinism scope stated explicitly: same seed + scenario + platform +
  **numpy version** (NumPy does not promise stable `Generator` distribution
  algorithms across releases; `tests/test_rng.py` pins raw and normal draws
  under numpy 2.5.1 as a loud gate).

### Changed (M2 — **PHYSICS CHANGE: every trajectory shifts; 0.3.0 hashes and session logs no longer reproduce**)

- **Turbine specific work depends on drum and condenser pressure.**
  `w = eta_t · Δh_s`, the isentropic drop from saturated vapour at `p_drum`
  to the wet region at `p_cond`; `eta_t` (0.799126) is derived so that `w`
  equals `turbine.w_design` (780 kJ/kg) at the design state, which keeps the
  60 MW / 76.923 kg/s / droop anchors exact. Condenser backpressure now
  costs output: −1.414 %/kPa at rated. `h_exh = h_g − w` keeps the energy
  audit exact. The throttling loss across the governor valve is not modelled.
- **Config key renamed** `turbine.w_spec` → `turbine.w_design`.
  `TurbineParams.w_spec` → `w_design`; `Turbine.p_mech(y)` → `p_mech(y, w)`;
  `Turbine.deriv` takes `w`.
- **Protection: `COND_P_HIHI`** (cond_pressure > 18 kPa for 5 s, latching →
  turbine trip; legend `COND PRESS / HIGH HIGH`). The table has 20 conditions.
- Canonical cascade shifts ≤ 0.30 s; ordering and first-out unchanged (tables
  in HANDOFF).

### Added (M2)

- `hotwell.components.turbine.isentropic_drop(p_in, p_cond)`,
  `Turbine.set_design`, `Turbine.specific_work`, `Turbine.eta_t`.
- Steam-property fits `s_f(p)`, `s_g(p)` (derived s_g = s_f + h_fg/T),
  `sf_t(T)`, `hg_t(T)`; the generator gains an oracle-free s_f transcription
  guard. `scripts/audit_steam_props.py` audits all typed tables and fits
  against IAPWS-97 (optional `iapws`, not a dependency).
- `scripts/run_scenario.py --fidelity two_state_1e|astrom_bell_3e`;
  `scripts/steady_state.py` prints the turbine sensitivities.

### Added (M3 — hash-neutral at defaults)

- **Sensor noise**, config `sensors.noise.<instrument>: {sigma, tau}`
  (instrument units; `tau = 0` white, `tau > 0` exact AR(1)/OU, started
  stationary). Empty by default (baseline adds an empty `sensors.noise: {}`).
- **Sensor fault kinds** `drift` (`rate`, optional `max_bias`), `lag`
  (`tau_s`, starts at the current truth, no jump), `noise_increase`
  (`factor`); `stuck` and `bias` unchanged. Pipeline order: truth → lag →
  bias/drift → noise → stuck → clamp → quantize. At most one fault per
  instrument.
- **Draw contract (I2)**: every instrument draws one standard normal from
  `sensor.<instrument>` on every `step()`, whatever its sigma, fault or the
  plant state; `SensorBank.last_draws` exposes them. The steady-state init
  sample is noise-free and draws nothing.
- `sensor_fault` events are validated at scenario load (target, kind,
  required params, ranges); `SensorFault` validates itself.
- `hotwell.historian.TRUTH_SIGNALS` (`m_peg`, `m_relief`, `q_fire`, `p_mech`)
  and `INDICATION_SIGNALS` (I5); a test fails on any unclassified historian
  signal.
- `SensorBank(noise=None, streams=None, dt=0.05)`; `sample(t, truth, noisy=True)`.

### Added (M4 — hash-neutral at defaults)

- **Load ramps:** `set_load` takes optional `ramp_s`, a linear ramp of the
  block's scheduled `p0` over round(ramp_s/dt) steps with an exact endpoint,
  advanced once per step after events/actions and before the controllers
  (frozen during RK4). A new `set_load` on the same block replaces an active
  ramp, starting from the current value. No `ramp_s` keeps the old step
  behaviour.
- **Load process noise:** config `loads.noise.<block>: {sigma_w [W], tau [s] > 0}`,
  an OU deviation `LoadBlock.p_dev` from the schedule, on stream `load.<block>`.
  It starts at zero (not stationary; see `components/loads.py`). Demand is
  (p0 + p_dev) floored at 0. One draw per block per step always (I2). Empty
  by default.
- `hotwell.components.loads.LoadDriver` (`Simulator.load_driver`); `set_load`
  events are validated at scenario load.
- `scripts/quiet_day.py` + `tests/test_quiet_day.py`: the 24-h acceptance run
  (both fidelities), marked `slow` and excluded from the default `pytest`
  (`pytest -m slow -s`). Registered in `pyproject.toml`.
- `scripts/level_mode_ringdown.py`: ring-down / damping estimate of the slow
  drum-level mode under three-element control.

### Changed (M4b — control retune; AB + 3E hashes change, two_state + 1E unchanged)

- **Three-element level trim retuned** `control.drum_level_3e.trim` kp 15 →
  30, ki 0.15 → 0.075 (integral time 100 → 400 s). The old tuning left the
  AB drum + 3E with a ~1890 s drum-level mode at negative damping (ζ ≈ −0.02,
  pre-existing in 0.3.0, found by the M4 quiet day). Reduced model:
  unstable iff Ti < κ·ρA ≈ 116 s, from the AB drum's sustained inverse gain.
  New ring-down ζ ≈ 0.44; the AB quiet day goes from 56 alarm activations to 0.
  AB cascade shifts ≤ 0.30 s. Pegging-steam feedforward was tried and rejected
  (it doesn't damp the mode).
- `test_ab_3e_slow_level_mode_is_damped` is no longer an xfail.
- `scripts/level_mode_ringdown.py` reports the load-step peak, the level at
  1800 s, a half-cycle ζ estimate and the late/first-peak envelope ratio.

### Added (M5 — hidden physical faults; hash-neutral, active only when events fire)

- New scenario events (module `hotwell.faults`, factors in `Discrete`, frozen
  during RK4, optional `ramp_s` with an exact endpoint):
  `pump_degrade` (per pump, H0·f), `valve_degrade` (frv|lcv, Cv·f),
  `actuator_stuck` (fw_valve|throttle|firing|da_lcv, optional `t_end`;
  position frozen while the controller output keeps moving), `actuator_slow`
  (slew limit·f), `firing_degrade` (combustion efficiency·f),
  `condenser_fouling` (load-dependent condenser term·f, separable from
  additive air ingress by load dependence). Validated at scenario load. A
  zero-magnitude fault (f = 1) is bit-identical to no fault.
- `tube_leak` is deferred to M5b (it needs the makeup system).
- API: `solve_path_flow(..., head_factors=)`, `Actuator.deriv(..., stuck,
  rate_factor)`, `Condenser.p_cond(..., fouling_factor)`, `Simulator.fault_driver`.
- `scripts/fault_detectability.py`: rough oracle-twin detectability sweep.

### Added (M5b — hotwell makeup system + tube_leak; STATE-hash-neutral, observation contract grows)

- **Makeup system:** CST (atmospheric, 30 °C, unlimited) → makeup valve
  (direct command, no lag) → condenser, by vacuum drag-in
  (Δp = p_atm + ρ g z_cst − p_cond). Cv is derived so the valve passes
  `makeup.capacity_design` (10 kg/s) wide open at design condenser pressure.
  Makeup-only, no reject path.
- **Hotwell level loop** `hotwell_level` (setpoint −0.15 m, kp 13, ki 0.044,
  auto/manual) → makeup valve. It stays exactly closed in normal operation.
- **PI anti-windup option** `anti_windup: backcalc|conditional` (default
  `backcalc`, unchanged for every existing loop); the hotwell loop uses
  `conditional`. With back-calculation the integrator absorbed −kp·e while
  the valve sat closed during a CP outage and kicked it open with the level
  above setpoint (found by gate G1). The loop also starts with I = 0 rather
  than a bumpless `initialize`.
- **CP suction protection:** instruments `cp1_npsh_margin`, `cp2_npsh_margin`
  and conditions `CP1_SUCTION` / `CP2_SUCTION` (< 0.25 m for 5 s, latching,
  trip_pump). Protection table: 22 conditions.
- **`tube_leak {m_dot_design, ramp_s}`:** saturated liquid from the drum water
  space, m·√(p/p_design). It enters only the global mass/energy balances of
  both drum models.
- **Audit:** leak and makeup boundary terms (trapezoid-integrated); condenser
  duty net of makeup heating; `AuditReport.mass_leak_integrated`,
  `mass_makeup_integrated`.
- **Contracts:** `OBSERVATION_SPEC` +4 appended (`makeup_flow`,
  `makeup_valve_pos`, `cp1_npsh_margin`, `cp2_npsh_margin`); stream IDs
  1022–1025; actions `loop.hotwell_level.mode`, `makeup_valve.manual_cmd`;
  `TRUTH_SIGNALS` += `m_leak`; `makeup_valve` is a target of `actuator_stuck`
  and `valve_degrade`. `Commands.mu_x`; `Aux.m_makeup/h_makeup/m_leak/h_leak`.
- Observation goldens re-pinned; **all six state goldens unchanged** (G1).

### Added (M6 — procedures and the background operator; hash-neutral)

- `hotwell/data/procedures/*.yaml`: NOP-01 condensate pump swap, NOP-02 feed
  pump swap (templated `{from}`/`{to}`, either direction), NOP-03 frequency
  trim, NOP-04 alarm acknowledgement. Conditions are data, never `eval`; every
  action key is checked with `check_schema` at load. `hotwell.data.builtin_procedures()`.
- `hotwell.procedures`: `load_procedures`, `validate`, `ProcedureRunner`
  (one procedure at a time with a FIFO queue; reaction delay fixed, default 5 s,
  or lognormal from the `operator` stream; reads only the Observation and
  `Simulator.loop_state()`; shift log; no casualty response).
- `hotwell.recorder`: `ActionRecorder` logs every scenario event and submitted
  action per tick and emits a scenario (half-tick-early stamps) that replays
  bit-identically, including same-tick event/action collisions; `drive()`.
- `Simulator.loop_state()`: read-only controller state.
- `scripts/quiet_day.py --operator closed-loop` (now the default): NOP-03 every
  300 s plus a CP swap at 06:00 and an FP swap at 18:00. `--operator fixed`
  reproduces the M4 runs.

### Added (M7 — plant description and operator manuals; no simulator change)

- `docs/manual/` 00–08: index/conventions, plant description, instrumentation,
  controls, protection, normal procedures (rendered from the procedure YAML),
  alarm response (one section per window), symptom-based abnormal procedures
  AOP-01..09, model limitations.
- `scripts/gen_manual.py [--check]`: regenerates the GENERATED blocks (design
  point from a live steady-state init, equipment, instruments, actions, loops,
  protection, procedures, per-window `arp_<ID>` headers).
- `hotwell.units`: SI → customary affine table, constants copied exactly from
  hotwell-panel `displayunits.py` (condenser as inHg vacuum; currents in A).
- `tests/test_manual_sync.py`: blocks current; windows ↔ sections; procedures
  rendered; every backticked name real (templates resolved); every
  `<!-- src: path::Symbol -->` resolves; units cover the instruments exactly;
  no fault-injection event names (answer-key hygiene).

## 0.3.0 — 2026-08-29

Station-service pump motor loads on the islanded bus. **Physics change**:
every scenario trajectory shifts (measured shifts in the canonical cascade are
≤ 0.2 s — see HANDOFF); state-history hashes from 0.2.0 sessions do not
reproduce under 0.3.0.

### Added

- **Pump motors load the generator.** Each running or starting pump draws
  `p_motor_rated · (0.25 + 0.75 · p_hyd/p_hyd_rated)` from the bus — the same
  no-load-floor-plus-hydraulic-power shape as the ammeter proxy, so wattage
  and current agree by construction. A stopped or tripped pump draws nothing,
  even while coasting (contactor open); motor inrush is not modeled. The draw
  is frequency-independent, consistent with the pump model whose shaft speed
  does not track bus frequency. New config keys
  `pumps.<class>.p_motor_rated` [W] (condensate 40 kW, feed 1.0 MW in the
  baseline; **0 disables the feature** and restores 0.2.0 behavior).
- `Aux.p_station_service` [W] — the summed draw, part of `Aux.p_elec`.
- `scripts/run_scenario.py --events` prints every alarm transition, so the
  HANDOFF cascade tables regenerate from committed code.

### Changed

- **`load_mw` is the commanded GROSS output, station service included.**
  `initialize_steady_state` sets the abstract blocks to
  `load_mw − p_station_service` by a fixed-point iteration around the root
  solve (contracts ~1/80 per pass; 1 kW tolerance), so the droop equilibrium
  stays exactly at f0 and `mw_out` reads `load_mw` at t = 0. The §5.1 panel
  anchors (76.9 kg/s steam, 87.1 kg/s feed, 60.0 MW at 60.00 Hz) are
  preserved to the displayed digit. The alternative — blocks at full
  `load_mw`, gross 61 MW — was rejected: it invalidates the plan-locked
  anchors.
- `Loads.p_elec` takes a `station_service` term (default 0.0).
- Steady-state init is now gated by the T2-grade equilibrium measure
  (scaled |ydot|max < 1e-7 raises) instead of relying on hybr's
  progress flag, which proved warm-start-history-dependent near convergence.

### Measured (regenerate with the quoted commands)

- 60 MW design point: station service 1040.7 kW (CP-1 + FP-1), blocks
  58.96 MW, `p_elec` 60.000 MW at 60.0000 Hz
  (`pytest tests/test_station_service.py -s`).
- FP-2 start: `p_elec` 60.000 → 60.33 MW (settled; +253 kW station service —
  three-element control pulls the FRV back as the pumps share flow). CP-2
  start: +23 kW — real but below the 0.1 MW meter resolution; the ammeter is
  the visible cue.
- Canonical cascade (`run_scenario.py cp1_trip_unrecovered --events`): every
  event within 0.2 s of the 0.2.0 table; FP1_SUCTION +92.65 → +92.80 s,
  DRUM_LVL_LOLO +127.35 → +127.30 s; first-out chain unchanged.

## 0.2.0 — 2026-07-26

Panel-precursor release (PLAN-panel.md §11). Three additions, no physics
changes; the canonical scenarios and their acceptance tests are unaffected.

### Added

- **Manual trip actions** `trips.manual_mft` and `trips.manual_turbine` — the
  covered manual-trip pushbuttons every real control board carries. Effect is
  identical to the corresponding protective action by construction (both call
  the same `Simulator._do_mft` / `_do_turbine_trip`); the first-out record
  carries `MANUAL_MFT` / `MANUAL_TURBINE_TRIP` so a consumer can tell an
  operator-initiated trip from a protection-initiated one. Pressing a button
  whose trip is already latched is rejected-and-recorded, never raised. Manual
  trips carry no engine latch, so `trips.reset` clears them once the plant
  permits — the same convention as scenario-injected pump trips (D14).
- **Optional `label:` on protection-table entries** — 1-2 lines of at most 12
  characters, the engraved legend for an annunciator window; defaults to the
  bare id via `Condition.legend`. All 19 shipped conditions now carry one.
  Pure display data: the protection engine never reads it.

### Changed

- **Package-data migration (breaking for path-based consumers).**
  `configs/baseline.yaml`, `data/protection.yaml`, and `scenarios/*.yaml` moved
  into `src/hotwell/data/`, reachable through `importlib.resources`-backed
  accessors:

  | Accessor | Returns |
  |---|---|
  | `hotwell.data.baseline_config_path()` | traversable to the baseline config |
  | `hotwell.data.protection_table_path()` | traversable to the protection table |
  | `hotwell.data.builtin_scenarios()` | `{stem: traversable}` for the canonical scenarios |
  | `hotwell.data.read_text(resource)` | text of a packaged resource *or* a user path |

  `load_config()`, `load_protection_table()`, and `load_scenario()` all default
  to the packaged copies and still accept an explicit path override. `hotwell`
  therefore runs from any working directory with no repo checkout present —
  required by the panel (installed as a dependency) and by any PyPI release.

  Migration: replace `"scenarios/load_step.yaml"` with
  `hotwell.data.builtin_scenarios()["load_step"]`. `scripts/run_scenario.py`
  now takes a bare scenario name as well as a path.

  Removed constants: `hotwell.plant.DEFAULT_CONFIG`,
  `hotwell.protection.tables.DEFAULT_TABLE` (both were repo-root-relative).

### Notes

- `Simulator._do_mft` / `_do_turbine_trip` were extracted from
  `_apply_protective_actions` as a behavior-neutral refactor (verified: the
  37-test 0.1.0 suite passed unchanged before the manual-trip actions were
  added) so that "identical semantics" is structural rather than duplicated.

## 0.1.0 — 2026-07-26

Phase 1: headless deterministic steam-plant core. Two-state and Åström-Bell
drum models, three-element feedwater, protection/alarm engine with first-out,
sensor faults, historian, scenarios, mass/energy audit. See `HANDOFF.md`.
