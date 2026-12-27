# Design note: steam-driven feed pump

Decided by Alan, 2026-12-26 (`PLAN-0.6.md`, item 3): with the option on, FP-2 is the
steam-driven pump (no third pump), and only the operator starts it. Optional; off in the
standard plant, whose results do not change.

## What it does

A small turbine turns FP-2 instead of a motor. It takes main steam from the drum and
exhausts to the deaerator. FP-1 keeps its motor. Either pump can carry the full feed.

| FP-2 alone, 60 MW start | Value |
|---|---|
| Pump shaft power, rated flow | 0.954 MW |
| Main steam to the drive | 3.06 kg/s |
| Pegging steam | 7.41 kg/s, was 10.20: the exhaust heats the deaerator |
| Motor load on the bus | 0.04 MW, was 1.04 |
| Time to the run lamp after a start | 20 s |

Measured by `tests/test_steam_pump.py` (run it with `-s`); both drum models agree.

## Model

The equations are in `components/steam_pump.py`. The choices behind them:

- **Speed is a real state:** drive torque minus load torque, over inertia. The electric
  pumps use a lag towards full speed, which cannot show overspeed.
- **Steam flow** follows valve position and drum pressure only (the valve is choked).
- **Work per kg** is 50 % of the ideal expansion at rated speed (633.5 kJ/kg ideal at
  8 MPa) and falls to zero at standstill. Torque is then finite at standstill, twice the
  rated value.
- **Pump efficiency 86 %.** The electric pump draws 1.0 MW for the same 0.82 MW of water
  power; 86 % leaves 95 % for its motor. `PLAN-0.6.md` had 80 %, which would have made
  this pump need more shaft power than the motor takes from the bus.
- **Shaft work leaves the energy audit**, as motor power does: the pumps do not heat the
  feedwater in this model.
- **Deaerator:** the exhaust reduces the pegging steam. When the condensate cannot take
  up its heat, steam is vented to atmosphere and counted in both audits.
- **Sizes** (drive efficiency, run-up time, bearing friction, valve times) are typical
  choices, not from a data sheet.

Left out: warm-up of a cold turbine, steam stored in the drive, minimum-flow
recirculation of the pump.

## Control and trips

- A speed controller moves the steam valve. The setpoint rises at 5 % per second.
- The operator sets 90 to 105 % speed. **Head falls with the square of speed.** At 60 MW,
  98 % is enough; at 95 % the feed valve is wide open and the drum level falls.
- Three-element level control adds the drive steam to the steam flow.
- Trips: overspeed 115 % (own transmitter), drum pressure below 4.0 MPa for 5 s, low
  suction margin as for the other pumps, by hand. A dead bus does not trip it.
- 4.0 MPa also keeps the run above the 3 MPa limit of the drum's steam properties.

## Blackout

From 60 MW with FP-2 alone and settled, turbine tripped by hand, no operator action:

| | Two-state drum | Åström-Bell drum |
|---|---|---|
| FP-2 runs for | 868 s | 293 s |
| Stopped by | low steam pressure | low suction margin: deaerator empty |
| Water fed | 2.1 t | 7.3 t |
| Steam vented at the deaerator | 0.77 t | 0.42 t |
| Drum water | 10.7 to 12.0 t | 35.0 to 41.8 t |

The two differ because the drum level does. In the two-state model the level rises when
firing stops and the feed valve shuts within 40 s; the pump then idles on drum steam. In the
Åström-Bell model the level shrinks by 0.5 m and feeding goes on until the deaerator is
empty.

**The gain is limited**, as the plan expected: no condensate arrives, the fire is out,
and nothing can restart the plant. A dead bus stays dead; `trips.reset` does not bring it
back. If FP-2 is not running when the bus dies, the run ends at once, as in the standard
plant.
