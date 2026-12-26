# hotwell 0.6: plan (DRAFT)

Status: **draft, started 2026-12-26. Nothing here is approved for implementation.**
It holds one item so far. Other candidates are in HANDOFF, "For future investigation";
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
