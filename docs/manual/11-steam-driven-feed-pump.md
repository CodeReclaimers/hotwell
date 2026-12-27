# 11 Steam-driven feed pump (optional equipment)

The standard plant does not have this equipment. When it is switched on in the
plant configuration, FP-2 is turned by a small steam turbine instead of a motor,
and everything in this chapter is added to the board and to the action list. The
other chapters still apply, except that NOP-02 is replaced by the version below.

The drive takes main steam from the drum, beside the turbine, and exhausts to
the deaerator. It needs no electric power. FP-1 keeps its motor.
<!-- src: src/hotwell/components/steam_pump.py::SteamDrive -->

## Equipment

<!-- BEGIN GENERATED: sp_equipment -->
| Equipment | Data (baseline config) |
|---|---|
| Pump | as FP-1; 86% efficient at rated flow |
| Drive | single-stage turbine, 50% of the ideal work at rated speed; 5 s from standstill to rated speed at rated torque, unloaded |
| Steam control valve | 60% open at rated load; lag 0.5 s, max slew 0.5 /s |
| Speed controller | setpoint moves 5% of rated speed per second; 100% speed unless the operator changes it |
<!-- END GENERATED: sp_equipment -->

The exhaust heats the deaerator, so less pegging steam is needed while the pump
runs. If no condensate arrives, the exhaust is vented to atmosphere.
<!-- src: src/hotwell/components/deaerator.py::Deaerator.pegging_and_vent -->

## Instruments

<!-- BEGIN GENERATED: sp_instruments -->
| Instrument | Measures | SI unit | SI range | Resolution | Customary range |
|---|---|---|---|---|---|
| `fp2_speed` | FP-2 speed, fraction of rated | - | 0 … 1.3 | 0.001 | 0 … 130 % |
| `fp2_steam_flow` | main steam flow to the FP-2 drive | kg/s | 0 kg/s … 10 kg/s | 0.02 kg/s | 0.0 … 79.4 klb/hr |
| `fp2_valve_pos` | FP-2 drive steam control valve position | - | 0 … 1 | 0.005 | 0 … 100 % |
<!-- END GENERATED: sp_instruments -->

`fp2_current` reads zero: there is no motor. `steam_flow` is still the turbine
alone; the three-element drum level control adds `fp2_steam_flow`.
<!-- src: src/hotwell/control/loops.py::ControlSystem._fw_cmd -->

## Controls

<!-- BEGIN GENERATED: sp_actions -->
| Action | Type | Bounds | Effect | Accepted when |
|---|---|---|---|---|
| `fp2.speed` | float | 0.9 … 1.05 | FP-2 speed, fraction of rated | always |
| `loop.fp2_speed.mode` | str |  | FP-2 speed (steam control valve) loop auto|manual | always |
| `fp2_valve.manual_cmd` | float | 0 … 1 | FP-2 steam control valve manual command | fp2_speed loop in manual |
<!-- END GENERATED: sp_actions -->

- `fp2.start` opens the stop valve and the speed controller brings the pump up in
  about 20 s. `fp2.stop` shuts the steam. Starting needs steam, not a live bus.
- `fp2_running` lights at 95 % of the speed asked for.
- **`fp2.speed`** trades steam against room on the feed valve. The pump's head
  falls with the square of its speed: when `fw_valve_pos` nears fully open, raise
  the speed. At 60 MW do not go below about 97 %.
- Nothing starts this pump by itself when FP-1 trips.
<!-- src: src/hotwell/control/steam_pump.py::SpeedController -->

<!-- BEGIN GENERATED: sp_procedures -->
### NOP-02 — Feed pump swap (<from> running -> <to>)

Transfer feedwater duty from the running feed pump to the standby pump while holding drum level.

Parameters: `<from>` (e.g. `fp1`), `<to>` (e.g. `fp2`).

**Applies when:** `<from>_running` is on; `<to>_running` is off; `<to>_tripped` is off.

**Steps**

1. **Start <to>. Confirm the run lamp.**
   - Action: `<to>.start` = true
   - Expect within 60 s: `<to>_running` is on. Otherwise go to *standby_failed*.
2. **Run both pumps in parallel for one minute; confirm suction margin on both.**
   - Wait 60 s, then confirm: `<to>_npsh_margin` > 1.0; `<from>_npsh_margin` > 1.0. Otherwise go to *stop_new_pump*.
3. **Stop <from>. Confirm the run lamp goes out.**
   - Action: `<from>.stop` = true
   - Expect within 15 s: `<from>_running` is off. Otherwise go to *stop_failed*.
4. **Verify <to> alone holds feed flow and drum level for two minutes.**
   - Wait 120 s, then confirm: `<to>_running` is on; `drum_level` > -0.1; `drum_level` < 0.1. Otherwise go to *restore_original*.

**Contingencies**

- *standby_failed*: <to> did not start. Leave <from> in service and report to the shift supervisor. Outcome: aborted.
- *stop_new_pump*: Parallel run unsatisfactory. Stop <to>, leave <from> in service, and report. Action: `<to>.stop` Outcome: aborted.
- *stop_failed*: <from> did not stop. Leave both pumps running and report. Outcome: aborted.
- *restore_original*: <to> alone is not holding drum level. Restart <from> and report. Action: `<from>.start` Outcome: aborted_restored.
<!-- END GENERATED: sp_procedures -->

## Alarms and trips

<!-- BEGIN GENERATED: sp_protection -->
| Id | Window legend | Condition | Reads | Delay | Latching | Action |
|---|---|---|---|---|---|---|
| `FP2_OVERSPEED` | FP-2 DRIVE / OVERSPEED | `fp2_speed` > 1.15 (> 115 %) | trip transmitter | 0 s | yes | trip FP-2 |
| `FP2_STEAM_LO` | FP-2 DRIVE / STEAM LOW | `drum_pressure` < 4 MPa (< 565 psig) | the instrument | 5 s | yes | trip FP-2 |
<!-- END GENERATED: sp_protection -->

The low suction margin trip of FP-2 works as in chapter 04. A dead bus does not
trip this pump.
<!-- src: src/hotwell/simulator.py::Simulator._by_steam -->

### FP2_OVERSPEED

The pump has tripped on its own speed transmitter.

1. Start FP-1 at once if it is not running; watch `drum_level`.
2. Compare the last readings of `fp2_speed` with 115 %. If they were lower, the
   instrument reads low and the controller followed it.
3. Do not restart FP-2 until the cause is known.

### FP2_STEAM_LO

Drum pressure is too low to drive the pump.

1. Use FP-1 if the bus is live.
2. Find why `drum_pressure` fell before resetting.

## Loss of the bus

With FP-2 running the pump goes on after a turbine trip, when all motors have
stopped. The fire is out and no condensate arrives, so it can use only the water
in the deaerator, and its steam comes out of the drum. It ends with
FP2_SUCTION when the deaerator is empty, or with FP2_STEAM_LO.

1. Watch `da_level`, `drum_level` and `drum_pressure`.
2. When the drum level is high enough, `fp2.stop` saves drum steam.

The bus cannot be restored: `trips.reset` leaves the breaker open.
<!-- src: src/hotwell/simulator.py::Simulator._do_reset -->

## Telling problems apart

| What you see | Likely cause |
|---|---|
| `fp2_steam_flow` and `fp2_valve_pos` higher than usual at the same speed and `feed_flow` | worn drive |
| `fw_valve_pos` further open than usual at the same speed and flow, `fp2_steam_flow` a little lower | worn pump |
| `fp2_valve_pos` does not move while `fp2_speed` drifts | steam valve stuck; speed rises as load falls, up to the overspeed trip after a large load reduction |
| `fp2_speed` steady but `fw_valve_pos` closing and `fp2_steam_flow` rising | speed instrument reads low |

## Limits of the model

No warm-up of a cold drive, no steam stored in it, no minimum-flow line on the
pump.
