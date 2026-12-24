# 09 Solar field and battery (optional equipment)

The standard plant does not have this equipment. When it is switched on in the
plant configuration, everything in this chapter is added to the board and to the
action list; the other chapters still apply.

Both are connected to the same bus as the generator:

> generator output = load on the bus − solar power − battery power

Battery power is positive when it discharges. So `mw_out` is the generator
alone, and `bus_load` is what the customers and the station pumps draw.
<!-- src: src/hotwell/components/solar.py::SolarField -->
<!-- src: src/hotwell/components/battery.py::Battery -->

## Equipment

<!-- BEGIN GENERATED: opt_equipment -->
| Equipment | Data (baseline config) |
|---|---|
| Solar field | 24 MW at 834 W/m² on level ground; latitude 35°, day 81 of the year; a cloud takes about 60 s to cross it; output changes at most 2.4 MW per second |
| Battery | 20 MW charging or discharging; 80 MWh, used between 10% and 90% charge; 5% lost each way; power fades out over the last 2% before a limit |
| Battery controller | generator target and manual power move at 6 MW per minute |
<!-- END GENERATED: opt_equipment -->

Neither can run the bus alone. After a turbine trip the bus is dead and both
disconnect; the operator reconnects them once the bus is back.
<!-- src: src/hotwell/simulator.py::Simulator._do_turbine_trip -->

## Instruments

<!-- BEGIN GENERATED: opt_instruments -->
| Instrument | Measures | SI unit | SI range | Resolution | Customary range |
|---|---|---|---|---|---|
| `sunlight` | sunlight on level ground | W/m2 | 0 W/m2 … 1500 W/m2 | 1 W/m2 | 0 … 1500 W/m2 |
| `solar_power` | solar field output | W | 0 MW … 40 MW | 0.1 MW | 0.0 … 40.0 MW |
| `bus_load` | total load on the bus, station service included | W | 0 MW … 100 MW | 0.1 MW | 0.0 … 100.0 MW |
| `battery_power` | battery power on the bus, + = discharging | W | -30 MW … 30 MW | 0.1 MW | -30.0 … 30.0 MW |
| `battery_charge` | battery charge, fraction of nameplate energy | - | 0 … 1 | 0.001 | 0 … 100 % |
<!-- END GENERATED: opt_instruments -->

`sunlight` is a light sensor beside the field, not a figure worked out from the
solar power. The lamps `solar_connected` and `battery_connected` show the two
breakers.

## Controls

<!-- BEGIN GENERATED: opt_actions -->
| Action | Type | Bounds | Effect | Accepted when |
|---|---|---|---|---|
| `solar.limit_mw` | float | 0 … 40 | highest solar output the inverter may deliver [MW] | always |
| `solar.connect` | bool |  | connect/disconnect the solar field | bus energized |
| `loop.battery.mode` | str |  | battery controller auto|manual | always |
| `battery.gen_target_mw` | float | 0 … 75 | generator output the battery holds in auto [MW] | always |
| `battery.power_mw` | float | -30 … 30 | battery power, + = discharging [MW] | battery loop in manual |
| `battery.connect` | bool |  | connect/disconnect the battery | bus energized |
<!-- END GENERATED: opt_actions -->

**Battery in automatic.** The operator sets the generator output wanted,
`battery.gen_target_mw`. The battery supplies or absorbs the difference between
that and what the bus needs, so it covers clouds and load changes from second to
second. Lower the target to discharge, raise it to charge. The controller works
from `mw_out` and `battery_power`, so a wrong reading on either misleads it.
<!-- src: src/hotwell/components/battery.py::BatteryController.command -->

**The governor still controls frequency.** Its load reference has to follow the
target. If it does not, frequency settles off 60 Hz, about 1 Hz for each 20 MW of
difference. NOP-05 moves both.

**Battery in manual.** `battery.power_mw` sets the power directly. The generator
then takes every cloud and load change. On the change to manual the battery keeps
its present power; on the return to automatic it starts from the present
generator output. Neither makes a jump.

**At a charge limit** the battery fades out over several minutes and the generator
takes the rest. Nothing trips.

## Planning the day

The load is lowest at night and highest in the evening, after the sun has gone.
The battery is large enough to lower the evening peak only if it was charged
before it.

- Charge at night and around noon, discharge in the evening. NOP-05 sets each new
  generator output.
- On a clear day the solar power can take the generator below the lowest load the
  plant is tested at. Charge the battery then, or limit the field with
  `solar.limit_mw`.
- Clouds take energy as well as power. Compare `battery_charge` with the plan
  through the afternoon, and raise the generator early if it is behind. A plan
  made at midnight for average sun can leave the battery empty before the peak
  is over.
- **Keep discharge at 12 MW or less if the plant must survive losing the battery.**
  At 14 MW a sudden loss can shed the non-vital load, and at 16 MW it does.

<!-- BEGIN GENERATED: opt_procedures -->
### NOP-05 — Move the generator to <target_mw> MW with the battery in automatic

Change how much the battery charges or discharges by moving the generator output, as the plan for the day requires.

Parameters: `<target_mw>` (e.g. 50.0).

**Applies when:** `breaker_closed` is on; `battery_connected` is on.

**Steps**

1. **Set the new generator target. The battery takes up the difference to the load.**
   - Action: `battery.gen_target_mw` = <target_mw>
2. **Let the battery start to move.**
   - Wait 30 s, then confirm: `battery_connected` is on.
3. **Move the governor load reference with it, keeping frequency near 60 Hz.**
   - Move `governor.load_ref_mw` by −20 MW per Hz of error (at most 2 MW per move, 30 s apart, up to 30 moves) until `frequency` is within 60 ± 0.02 Hz.
4. **Confirm the battery is not close to empty or full.**
   - Wait 60 s, then confirm: `battery_charge` > 0.15; `battery_charge` < 0.85. Otherwise go to *replan*.

**Contingencies**

- *replan*: The battery is close to a limit and will soon stop helping. Choose a target nearer the load minus the solar power. Outcome: replan.
<!-- END GENERATED: opt_procedures -->

## Alarms

<!-- BEGIN GENERATED: opt_protection -->
| Id | Window legend | Condition | Reads | Delay | Latching | Action |
|---|---|---|---|---|---|---|
| `GEN_LO` | GENERATOR / LOW OUTPUT | `mw_out` < 34 MW (< 34.0 MW) | the instrument | 30 s | no | alarm only |
| `BATT_LO` | BATTERY / LOW CHARGE | `battery_charge` < 0.15 (< 15 %) | the instrument | 10 s | no | alarm only |
| `BATT_HI` | BATTERY / HIGH CHARGE | `battery_charge` > 0.85 (> 85 %) | the instrument | 10 s | no | alarm only |
<!-- END GENERATED: opt_protection -->

### GEN_LO

The generator is below the range the plant is tested in.

1. In automatic, raise the generator target; the battery charges with the difference.
2. If the battery is nearly full, limit the solar field instead.

### BATT_LO

The battery will soon stop discharging and the generator will take its share.

1. Raise the generator toward `bus_load` minus `solar_power` now, in steps (NOP-05),
   rather than letting the battery fade out during the peak.

### BATT_HI

The battery will soon stop charging.

1. Lower the generator target, or limit the solar field if the generator is already low.

## Telling problems apart

| What you see | Likely cause |
|---|---|
| `solar_power` and `sunlight` fall together | a cloud |
| `solar_power` falls, `sunlight` does not | part of the field lost, or the operator's limit |
| `sunlight` falls, `solar_power` does not | light sensor fault, or a cloud that has not crossed the field yet (wait two minutes) |
| `battery_connected` goes out, `battery_power` drops to zero | battery trip |
| battery stops short of the power asked for, charge not near a limit | battery power reduced |
| `battery_charge` moves faster than `battery_power` explains | less capacity than the nameplate, or a drifting charge instrument |
| `mw_out` + `solar_power` + `battery_power` differs from `bus_load` | one of the four instruments is wrong |

**After a battery trip:** frequency falls if it was discharging and rises if it was
charging. Move the governor load reference to restore 60 Hz (NOP-03), check whether
the non-vital load was shed, and reconnect the battery when the cause is known.

## Limits of the model

No ageing, temperature or self-discharge. The battery does not respond to
frequency, only to generator output. The field is level, without tracking, and
the sun follows the clock with noon at 12:00.
