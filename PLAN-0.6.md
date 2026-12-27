# hotwell 0.6: plan

Status: **all three items approved by Alan, built, and released in 0.6.0 (2026-12-27).** The
text below is the plan as written before the work. For what was built see `CHANGELOG.md`,
`docs/design/reboiler.md` and `docs/design/steam-pump.md`. One figure was corrected: item 3
and `scripts/steam_pump_sizing.py` assume 80 % pump efficiency, the built pump has 86 %.

It holds three items, and one deferred to 0.7. Other candidates are in HANDOFF, "For future investigation";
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

## Item 3: steam-driven feed pump

**Requested by** Alan, 2026-12-26: "add the steam-driven pump and defer the feed heater".

**What it is.** A feed pump turned by a small turbine instead of a motor. The turbine
takes main steam and exhausts to the deaerator. It needs no bus power, so it can run when
the electric pumps cannot. Optional, off by default.

**Order.** Last of the three. It can move to 0.7 without holding up the others.

### Steam needed

From `scripts/steam_pump_sizing.py` (0.5.0, steady state, one pump carrying all the feed;
pump efficiency 80 % and drive efficiency 50 % are assumed, not from a data sheet):

| Generator | Shaft power | Steam to the drive | Extra main steam after the saving below |
|---|---|---|---|
| 36 MW | 0.68 MW | 2.13 kg/s | 0.30 kg/s |
| 60 MW | 1.03 MW | 3.24 kg/s | 0.45 kg/s |
| 66 MW | 1.09 MW | 3.45 kg/s | 0.48 kg/s |

The exhaust heats the deaerator and so replaces most of its own weight in pegging steam.
The motor load, about 1 MW at rated flow, also leaves the bus.

### Proposed model

- Speed is a real state: drive torque minus pump torque over inertia. The electric pumps
  use a simple lag towards full speed instead, which cannot show overspeed.
- Steam supply valve moved by a speed controller; the operator sets the speed.
- Trips: overspeed, low suction margin (as the electric pumps), low steam pressure,
  manual. **Not** tripped by a dead bus.
- Candidate faults: supply valve sticking, speed controller drift, drive wear (more steam
  for the same work).

### Points that need care

1. **The deaerator during a blackout.** With the condensate pumps stopped there is no
   cold water to take up the exhaust heat, and the model holds deaerator pressure fixed.
   The exhaust then needs somewhere to go: a vent to atmosphere, counted in the mass and
   energy audits. This is the main physics question of the item.
2. **What it gains in a blackout is limited.** A dead bus also trips the furnace, and no
   condensate arrives. The pump can use only the water already in the deaerator (about
   6.9 t, or 79 s at rated feed; longer at low flow), and the steam it uses comes out of
   the drum. Run this case early, in both drum models, before building the rest.
3. **Flow solve.** `solve_path_flow` and `_split` take exactly two pumps, and half the
   run time is spent there. Settled by decision 1 below.
4. **Three-element level control** must count the drive steam, as for the reboiler.
5. **Existing lists.** `PUMP_NAMES`, the pump actions, the pump faults and the per-pump
   instruments name four pumps.

### Decided (Alan, 2026-12-26)

1. **With the option on, FP-2 is the steam-driven pump.** No third pump. One electric and
   one steam pump, each able to carry full flow; the two-pump flow solve stays. The plant
   then has one electric feed pump, and FP-2 has no motor current.
2. **Operator start only for now**, no automatic start when FP-1 trips.

## Deferred to 0.7: feed heater

Alan, 2026-12-26. A normal feed heater uses steam taken partway through the turbine, and
the present turbine is one stage with no such point. It needs:

- the turbine split into sections, with an extraction pressure that follows load;
- steam properties between 0.476 and 3 MPa, which neither fit covers;
- output, firing, feedwater temperature and drum behaviour re-tuned and re-measured with
  the option on.

A heater fed by main steam was considered and rejected: easy to add, almost no gain in
efficiency. Once there is an extraction, the reboiler could be supplied from it too, so
design the two together.
