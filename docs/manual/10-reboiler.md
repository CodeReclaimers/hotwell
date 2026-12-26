# 10 Reboiler for heating steam (optional equipment)

The standard plant does not have this equipment. When it is switched on in the
plant configuration, everything in this chapter is added to the board and to the
action list; the other chapters still apply.

The reboiler is a second user of main steam, beside the turbine. Main steam
condenses inside its tubes and boils separate water around them, which goes to
the customer as heating steam. The two waters never mix. The condensed main
steam, the drains, collects in a tank and returns to the deaerator.
<!-- src: src/hotwell/components/reboiler.py::Reboiler -->

## Equipment

<!-- BEGIN GENERATED: rb_equipment -->
| Equipment | Data (baseline config) |
|---|---|
| Reboiler | 10 MW to the customer at full demand; heating steam at 0.6 MPa; customer's water returns at 60 °C |
| Heat demand | none at 15 °C outdoors, full at -15 °C, linear between |
| Supply valve | 60% open at full demand; lag 2 s, max slew 0.1 /s; tube pressure held at or below 1.7 MPa |
| Drain tank | normal level 0.5 m; tubes flood from 0.8 m and are covered at 1 m |
| Low drum pressure limiter | starts to shut the supply valve at 7.7 MPa, shut at 7.3 MPa |
<!-- END GENERATED: rb_equipment -->

The heat is carried by the boiler: at a constant electrical load, 10 MW of heat
is 10 MW more firing. The hot drains save some pegging steam.
<!-- src: src/hotwell/components/deaerator.py::Deaerator.pegging_and_vent -->

## Instruments

<!-- BEGIN GENERATED: rb_instruments -->
| Instrument | Measures | SI unit | SI range | Resolution | Customary range |
|---|---|---|---|---|---|
| `outdoor_temp` | outdoor temperature | K | 223.2 K … 323.1 K | 0.1 K | -58 … 122 °F |
| `reboiler_steam_flow` | main steam flow to the reboiler | kg/s | 0 kg/s … 20 kg/s | 0.05 kg/s | 0.0 … 158.7 klb/hr |
| `reboiler_tube_pressure` | steam pressure in the reboiler tubes | Pa | 0 kPa … 2.5 MPa | 5 kPa | -15 … 348 psig |
| `reboiler_level` | reboiler drain tank level above its bottom | m | 0 m … 1.2 m | 0.001 m | 0.0 … 47.2 in |
| `heating_pressure` | heating steam pressure | Pa | 0 kPa … 2 MPa | 1 kPa | -15 … 275 psig |
| `heating_flow` | heating steam flow to the customer | kg/s | 0 kg/s … 20 kg/s | 0.05 kg/s | 0.0 … 158.7 klb/hr |
| `reboiler_valve_pos` | reboiler steam supply valve position | - | 0 … 1 | 0.005 | 0 … 100 % |
| `reboiler_drain_pos` | reboiler drain valve position | - | 0 … 1 | 0.005 | 0 … 100 % |
<!-- END GENERATED: rb_instruments -->

`steam_flow` is still the turbine alone. The reboiler's main steam is
`reboiler_steam_flow`; the three-element drum level control adds the two.
<!-- src: src/hotwell/control/loops.py::ControlSystem._fw_cmd -->

Lamps: `reboiler_open` shows the supply trip valve; `heat_limited` is lit while
the low drum pressure limiter or the operator's limit holds the supply valve
below what the heating pressure asks for.

## Controls

<!-- BEGIN GENERATED: rb_actions -->
| Action | Type | Bounds | Effect | Accepted when |
|---|---|---|---|---|
| `reboiler.open` | bool |  | open/shut the reboiler supply trip valve | shut: always; open: bus energized, no reboiler trip latched |
| `reboiler.heat_limit_mw` | float | 0 … 15 | highest heat to the reboiler [MW] | always |
| `loop.reboiler_pressure.mode` | str |  | heating pressure (supply valve) loop auto|manual | always |
| `reboiler_valve.manual_cmd` | float | 0 … 1 | reboiler supply valve manual command | reboiler_pressure loop in manual |
| `loop.reboiler_level.mode` | str |  | reboiler drain tank level loop auto|manual | always |
| `reboiler_drain.manual_cmd` | float | 0 … 1 | reboiler drain valve manual command | reboiler_level loop in manual |
<!-- END GENERATED: rb_actions -->

- **Heating pressure** is held by the supply valve.
- **Drain tank level** is held by the drain valve.
- **Heat is cut before electricity.** When drum pressure falls, a limiter shuts
  the supply valve in proportion, and has it fully shut before the low drum
  pressure alarm. It acts in automatic and in manual.
  <!-- src: src/hotwell/control/reboiler.py::ReboilerController.update -->
- **`reboiler.heat_limit_mw`** is the operator's own limit. With less heat than
  the customer wants, the heating pressure falls until the customer takes what
  is supplied.

The limiter helps when the boiler is short of heat for minutes or longer. It
cannot hold drum pressure through a sudden loss of firing.

## Planning the day

Heat demand is highest in the cold early morning; electrical demand is highest
in the evening. At the evening peak the feed valve has the least room left, so
a cold evening is the time to watch `fw_valve_pos` and `drum_level`.

<!-- BEGIN GENERATED: rb_procedures -->
### NOP-06 — Put the reboiler back in service

Restore heating steam after a reboiler trip or after closing the supply, once the cause is known and corrected.

**Applies when:** `breaker_closed` is on; `reboiler_open` is off.

**Steps**

1. **Limit the heat to 2 MW and clear any latched reboiler trip.**
   - Action: `reboiler.heat_limit_mw` = 2.0, `trips.reset` = true
2. **Open the supply trip valve.**
   - Action: `reboiler.open` = true
   - Expect within 5 s: `reboiler_open` is on. Otherwise go to *blocked*.
3. **Let the shell warm up.**
   - Wait 180 s, then confirm: `drum_pressure` > 7700000.0; `reboiler_level` < 0.75. Otherwise go to *hold_off*.
4. **Raise the limit to 6 MW.**
   - Action: `reboiler.heat_limit_mw` = 6.0
5. **Let drum pressure settle.**
   - Wait 180 s, then confirm: `drum_pressure` > 7700000.0; `reboiler_level` < 0.75. Otherwise go to *hold_off*.
6. **Remove the limit.**
   - Action: `reboiler.heat_limit_mw` = 15.0
7. **Confirm the heating pressure has recovered.**
   - Wait 420 s, then confirm: `heating_pressure` > 550000.0; `heating_pressure` < 700000.0. Otherwise go to *hold_off*.

**Contingencies**

- *blocked*: The supply did not open. A reboiler trip condition is still present; find it before trying again. Outcome: blocked.
- *hold_off*: Drum pressure, the drain tank or the heating pressure is not as expected. Keep the heat at 2 MW and find out why. Action: `reboiler.heat_limit_mw` Outcome: held_low.
<!-- END GENERATED: rb_procedures -->

## Alarms and trips

<!-- BEGIN GENERATED: rb_protection -->
| Id | Window legend | Condition | Reads | Delay | Latching | Action |
|---|---|---|---|---|---|---|
| `RB_LVL_HI` | REBOILER / LEVEL HIGH | `reboiler_level` > 0.75 m (> 29.5 in) | the instrument | 5 s | no | alarm only |
| `RB_LVL_HIHI` | REBOILER / LVL HIGH HI | `reboiler_level` > 0.9 m (> 35.4 in) | trip transmitter | 5 s | yes | trip the reboiler |
| `RB_LVL_LO` | REBOILER / LEVEL LOW | `reboiler_level` < 0.2 m (< 7.9 in) | the instrument | 10 s | no | alarm only |
| `HEAT_P_HI` | HEATING STM / PRESS HIGH | `heating_pressure` > 700 kPa (> 87 psig) | the instrument | 5 s | no | alarm only |
| `HEAT_P_HIHI` | HEATING STM / PRESS HI HI | `heating_pressure` > 800 kPa (> 101 psig) | trip transmitter | 1 s | yes | trip the reboiler |
| `HEAT_P_LO` | HEATING STM / PRESS LOW | `heating_pressure` < 500 kPa (< 58 psig) | the instrument | 30 s | no | alarm only |
<!-- END GENERATED: rb_protection -->

A reboiler trip shuts its steam supply and nothing else. A dead bus also trips
it (first-out label `REBOILER_TRIP:bus_dead`). To open it again the bus must be
live and the latched trip reset; use NOP-06.
<!-- src: src/hotwell/simulator.py::Simulator._trip_reboiler -->

### RB_LVL_HI

The tank is filling faster than it drains. From 0.8 m the tubes flood and the
heat falls.

1. Compare `reboiler_drain_pos` with its usual value. Wide open means the drain
   path is restricted: lower `reboiler.heat_limit_mw` until the level turns.
2. If the valve is not open, put the level loop in manual and open it.

### RB_LVL_HIHI

The reboiler has tripped on a flooded tank.

1. Confirm `reboiler_open` is out and `drum_pressure` settles.
2. Find why the tank did not drain before using NOP-06.

### RB_LVL_LO

The tank is close to empty.

1. Put the level loop in manual and close the drain valve partly.
2. Suspect `reboiler_level` itself if `reboiler_steam_flow` is steady.

### HEAT_P_HI

More heat goes in than the customer takes.

1. Check that `reboiler_valve_pos` is closing. If it is not, use
   `reboiler.open` to shut the supply.

### HEAT_P_HIHI

The reboiler has tripped on high heating pressure.

1. Compare `heating_flow` with `outdoor_temp`: on a cold day a low flow means
   the customer has stopped taking steam.
2. Return it with NOP-06 when there is demand and the supply valve moves.

### HEAT_P_LO

The customer gets less heat than wanted.

1. If `heat_limited` is lit, the limit is doing its work: look at
   `drum_pressure` and `firing_rate` first, then at the operator's limit.
2. If `reboiler_open` is out, see NOP-06.

## Telling problems apart

| What you see | Likely cause |
|---|---|
| `reboiler_tube_pressure` higher than usual at the same `reboiler_steam_flow` | fouled tubes |
| `reboiler_drain_pos` further open than usual at the same flow, level normal | restricted drain valve |
| `reboiler_drain_pos` less open than usual at the same flow, and `hotwell_level` falling or `makeup_flow` rising | tube leak: plant water goes to the customer |
| `heating_flow` low for the `outdoor_temp`, pressure normal | the customer takes less |
| `reboiler_valve_pos` does not move while the heating pressure drifts | supply valve stuck |
| `heating_pressure` steady to the last digit while the valve moves | instrument stuck |

## Limits of the model

No heat loss to the surroundings: with no demand and the supply shut, the heating
pressure stays where it is. Buildings follow the weather at once. The purity of
the customer's water, which would reveal a tube leak first, is not modelled.
