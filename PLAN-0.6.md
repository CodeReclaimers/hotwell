# hotwell 0.6: plan (DRAFT)

Status: **draft, started 2026-12-26. Nothing here is approved for implementation.**
It holds two items so far. Other candidates are in HANDOFF, "For future investigation";
they are not part of this plan until Alan puts them here.

## Item 1: branch a run into different random futures

**Requested by** the benchmark work (relayed 2026-12-26: plan it, do not build it yet).

**Need.** Copy a running simulator at a time t_q, then run the copy with new random
draws from t_q on. Repeating this with several salts (an integer that selects one
future) shows which outcomes depend on the noise and which do not. Today a consumer
has to overwrite generator state and read `Simulator._event_idx`, both private.

### 1a. `Simulator.reseed_future(salt: int)`

- Every stream in `STREAM_IDS`, created or not, continues from
  `SeedSequence([seed, STREAM_IDS[name], RESEED_TAG, salt])`. `salt` is an integer >= 0.
- `RESEED_TAG = 7001`, a named constant in `rng.py`. It must never be a stream ID and
  must not be 0 (`SeedSequence` pads short input with zeros, so a zero tag with salt 0
  would give the original stream). A test checks both.
- **It belongs on `Simulator`, not only on `StreamBank`.** `SensorBank` draws sensor
  noise in blocks of 4096 steps (204.8 s). Reseeding only the generators leaves the rest
  of the current block in use, so the sensor noise stays the same as in the original
  run for up to 204.8 s, while load noise changes at the next step. Measured on 0.5.0:
  sensor noise first differed 3897 steps (194.85 s) after t_q = 10 s and 1497 steps
  (74.85 s) after t_q = 130 s; with the block dropped as well, at step 1 both times.
  - `StreamBank.reseed(salt)` does the generators; `Simulator.reseed_future` calls it
    and then has `SensorBank` drop its block.
- Generators are changed in place, because consumers hold the generator objects.
- Kept: the present state of each noise process (the AR(1) values: noise with memory,
  where each value depends on the one before), the plant state, the hashes so far. Only
  future draws change, so readings do not jump at t_q.
- Calling it twice: the last call wins, and depends only on (seed, salt) and the time of
  the call.

### 1b. `Simulator.insert_events(events)` (optional)

- Adds scenario events after the current time. Refuses the whole call if any event is at
  or before `sim.t`. Events already applied are untouched.
- Events with equal times: existing ones first, then the new ones in the order given.
- New events get the same checks as at load and construction: known type and parameters,
  instrument exists, optional equipment present. Today those checks are split between
  `scenario.py` and `Simulator.__init__`; share them, do not copy them.
- Builds a new `Scenario`; the original object, which copies may share, is not changed.

### Requirements for both

- Deterministic in (seed, salt).
- No draw changes when neither is called: the golden hashes stand unchanged.
- Work on a `copy.deepcopy` of a `Simulator`. The hashlib objects cannot be deep-copied,
  so the caller now supplies copies through the memo. A `ProcedureRunner` holds the same
  `StreamBank`; it must be copied in the same `deepcopy` call, or it keeps drawing from
  the original run's bank.

### Tests, written first

1. Pinned first raw draws for one (seed, salt), as for the existing streams.
2. After a reseed, every stream differs from the original future **at the first step**,
   checked on the values used (`last_draws`), not on generator state, at a t_q in the
   middle of a sensor block. This is the test that catches the block problem.
3. Same salt twice: identical. Different salts: different. Streams first used after the
   call are covered.
4. Reseeding a copy leaves the original run bit-identical to one never copied.
5. `insert_events`: refused at and before `sim.t`; order at equal times; every refusal
   that loading a scenario gives; same result as a scenario that had the event from the
   start.

### Open questions

- **Recording.** `ActionRecorder` output replays from the scenario seed, so a run that
  was reseeded would not replay. Either record the reseed as an event (time and salt),
  or have the recorder refuse. Proposed: refuse at first. The benchmark does not need
  to record reseeded runs (its session, 2026-12-26).
- **A public `Simulator.snapshot()`** would remove the memo workaround. Not requested.

## Item 2: reboiler, a new load on main steam

**Requested by** Alan, 2026-12-26: "a new main steam load: a reboiler that provides
process and/or heating steam."

**What it is.** A heat exchanger. Main steam condenses on one side and boils separate
water on the other. The customer gets low-pressure steam that never mixes with the
plant's own water. The condensed main steam (the drains) goes back to the cycle.

**What it adds for the operator.** A second demand on the boiler that does not go
through the generator. Heat and electricity compete for the same firing and feed
capacity, and a change in heat demand disturbs drum pressure and level without any
change in load.

### Room in the present plant

From `scripts/reboiler_sizing.py` (0.5.0, one feed pump, steady state only; drains
return to the deaerator):

| Generator | Spare firing | Spare feed flow, as heat |
|---|---|---|
| 36 MW | 130.2 MW | 118.6 MW |
| 56 MW | 63.1 MW | 51.5 MW |
| 60 MW | 49.6 MW | 38.0 MW |
| 66 MW | 29.3 MW | **17.7 MW** |

The feed valve is the limit, not the burners. Main steam used is about 0.48 kg/s per MW.

**Size: 10 MW of heat** (about 4.8 kg/s of main steam, 6 % of rated turbine
flow). It leaves margin at the 66 MW peak without resizing the plant. Transients are not
checked yet and may set a lower limit.

### Proposed model

- Optional equipment, off by default, built like `solar` and `battery`: config section
  `reboiler`, own instruments, alarms, faults, procedure and manual chapter. The standard
  plant's hashes do not change.
- Main steam from the drum outlet, beside the turbine throttle, through a supply valve.
  It is throttled down to the shell pressure.
- One state for the boiling side (stored heat, so its pressure rises and falls with the
  balance of heat in and steam out) and one for the drain level.
- Heat transfer = UA x temperature difference, so fouling is a natural hidden fault.
- Controls: supply valve holds the customer steam pressure; drain valve holds the drain
  level. Heat demand follows outdoor temperature (see below).
- Trips: supply valve shuts on high customer steam pressure, on high drain level, and
  with the bus dead.
- Candidate faults: tube fouling, tube leak (main steam into the customer's side, a
  hidden loss of plant water), supply valve sticking, drain valve restriction.

### Points that need care

1. **Steam properties.** The pressure fits (`h_f`, `h_g`) hold for 3 to 12 MPa and the
   temperature fits for 30 to 150 C. Neither range covers a shell at 0.6 MPa (159 C),
   and out of range they give **wrong numbers with no error**: `h_f(0.4 MPa)` returns
   925 kJ/kg, where the temperature fit, in range there, gives 605. Extend the
   temperature family to about 200 C and add a range check, as a separate commit first.
   That must leave the existing coefficients, and so the golden hashes, unchanged.
2. **Deaerator heat balance.** Pegging steam is calculated to heat the condensate alone.
   Returned drains are hotter than the deaerator, so they must reduce the pegging steam,
   or the energy audit will not close.
3. **Level control.** Reboiler steam must be part of the steam flow used by three-element
   drum level control. Otherwise the level loop sees an unexplained loss. Note that the
   pegging draw is already unmeasured.
4. **Start-up solution.** `initialize_steady_state` solves the plant jointly; the
   reboiler joins that solve.
5. **Losing the reboiler at full duty** removes a steam load at once, which raises drum
   pressure. Check it against DRUM_P_HI and the safety valve in both drum models.

### Decided (Alan, 2026-12-26)

1. **Heating steam only for now**, no process steam.
2. **10 MW** for now.
3. **Drains return to the deaerator.**
4. **Customer feedwater is a fixed supply at a set temperature**, nothing further.
5. **When steam is short, heat is cut before electricity.**

### What follows from these (proposed, to settle before building)

- **Heat demand** follows outdoor temperature: zero above a balance temperature, rising
  in proportion to 10 MW at the coldest design temperature. The scenario gives outdoor
  temperature through the day, in the same form as `daily_load`. Demand therefore peaks
  in the cold early morning, away from the evening electrical peak.
- **Cutting heat first** needs an automatic action, not only a procedure. Proposed: a
  limiter that closes the supply valve in proportion as drum pressure falls, fully shut
  before the DRUM_P_LO setpoint (7.2 MPa) is reached. The operator also gets a heat limit,
  like the solar limit. The band comes from transient runs in both drum models.
- Cutting heat helps only when the plant is short of steam. It does not help a sudden
  frequency drop while the turbine throttle still has room to open, so load shedding on
  low frequency stays as it is.
