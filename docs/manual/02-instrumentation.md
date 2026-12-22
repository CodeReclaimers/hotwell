# 02 Instrumentation

Every value below is **sensed**: the true value, then any instrument fault,
then measurement noise (if configured), then clamped to the instrument's
range and rounded to its resolution. A reading pinned at the end of its range
may be beyond it.
<!-- src: src/hotwell/sensors.py::SensorBank.sample -->

## Instruments
<!-- BEGIN GENERATED: instruments -->
| Instrument | Measures | SI unit | SI range | Resolution | Customary range |
|---|---|---|---|---|---|
| `drum_pressure` | drum pressure | Pa | 0 kPa … 12 MPa | 10 kPa | -15 … 1726 psig |
| `drum_level` | drum level rel. NWL | m | -0.5 m … 0.5 m | 0.001 m | -19.7 … 19.7 in |
| `steam_flow` | main steam (throttle) flow | kg/s | 0 kg/s … 150 kg/s | 0.1 kg/s | 0 … 1190 klb/hr |
| `feed_flow` | feedwater flow to drum | kg/s | 0 kg/s … 150 kg/s | 0.1 kg/s | 0 … 1190 klb/hr |
| `condensate_flow` | condensate flow to DA | kg/s | 0 kg/s … 150 kg/s | 0.1 kg/s | 0 … 1190 klb/hr |
| `chest_pressure` | turbine steam chest pressure | Pa | 0 kPa … 12 MPa | 10 kPa | -15 … 1726 psig |
| `cond_pressure` | condenser pressure | Pa | 0 kPa … 20 kPa | 0.05 kPa | 24.0 … 29.9 inHg vac |
| `hotwell_level` | hotwell level rel. nominal | m | -1 m … 1.5 m | 0.001 m | -39.4 … 59.1 in |
| `da_level` | deaerator level rel. nominal | m | -2.5 m … 1 m | 0.001 m | -98.4 … 39.4 in |
| `da_pressure` | deaerator pressure | Pa | 0 kPa … 300 kPa | 1 kPa | -14.7 … 28.8 psig |
| `frequency` | bus/rotor frequency | Hz | 50 Hz … 70 Hz | 0.01 Hz | 50.00 … 70.00 Hz |
| `mw_out` | generator electrical output | W | 0 MW … 80 MW | 0.1 MW | 0.0 … 80.0 MW |
| `cp1_current` | CP-1 motor current (proxy) | A | 0 A … 100 A | 0.5 A | 0 … 100 A |
| `cp2_current` | CP-2 motor current (proxy) | A | 0 A … 100 A | 0.5 A | 0 … 100 A |
| `fp1_current` | FP-1 motor current (proxy) | A | 0 A … 500 A | 1 A | 0 … 500 A |
| `fp2_current` | FP-2 motor current (proxy) | A | 0 A … 500 A | 1 A | 0 … 500 A |
| `fw_valve_pos` | feed reg valve position | - | 0 … 1 | 0.005 | 0 … 100 % |
| `throttle_pos` | throttle valve position | - | 0 … 1 | 0.005 | 0 … 100 % |
| `firing_rate` | firing rate fraction | - | 0 … 1 | 0.005 | 0 … 100 % |
| `da_lcv_pos` | DA level control valve position | - | 0 … 1 | 0.005 | 0 … 100 % |
| `fp1_npsh_margin` | FP-1 NPSH margin | m | -5 m … 15 m | 0.05 m | -16.4 … 49.2 ft |
| `fp2_npsh_margin` | FP-2 NPSH margin | m | -5 m … 15 m | 0.05 m | -16.4 … 49.2 ft |
| `makeup_flow` | CST makeup flow to condenser | kg/s | 0 kg/s … 20 kg/s | 0.1 kg/s | 0 … 159 klb/hr |
| `makeup_valve_pos` | makeup valve position | - | 0 … 1 | 0.005 | 0 … 100 % |
| `cp1_npsh_margin` | CP-1 NPSH margin | m | -5 m … 15 m | 0.05 m | -16.4 … 49.2 ft |
| `cp2_npsh_margin` | CP-2 NPSH margin | m | -5 m … 15 m | 0.05 m | -16.4 … 49.2 ft |
| `spill_flow` | hotwell spill flow to CST | kg/s | 0 kg/s … 20 kg/s | 0.1 kg/s | 0 … 159 klb/hr |
| `spill_valve_pos` | spill valve position | - | 0 … 1 | 0.005 | 0 … 100 % |
<!-- END GENERATED: instruments -->

**What `drum_level` measures.** The drum-level transmitters (the instrument,
the level loop's input and the trip transmitter) read the **collapsed** level:
the water alone, as a pressure-difference transmitter does, calibrated to read
zero at normal water level at the design point. The physical surface (the
froth level, water plus the steam bubbles below it) is not instrumented. In
steady operation the two agree at every load; in transients they differ, the
froth level swelling more. The reading is not corrected for water density away
from the design pressure.
<!-- src: src/hotwell/plant.py::Plant.drum_level_measured -->

The plant configuration chooses this, with the key drum_level_reads in its
sensors section:

| Setting | The transmitters read |
|---|---|
| collapsed | the water alone (the standard configuration) |
| froth | the physical surface, bubbles included (the behaviour before this setting existed) |
| key missing | the same as froth, so that older configuration files behave as they did |

Any other value is refused when the plant is built. The setting matters only on
the Åström–Bell drum; the two-state drum has no steam below the surface, so both
settings read the same. This manual describes the standard configuration.
<!-- src: src/hotwell/plant.py::Plant.__init__; src/hotwell/data/baseline.yaml (sensors.drum_level_reads) -->

**What reads `frequency`.** The panel, the FREQ_LO and FREQ_HI alarms and the
operator. The governor and the speed protection (load shed, underfrequency
trip, overspeed trip) have separate speed transmitters, with the same noise and
resolution, that a fault on the panel instrument does not affect.
<!-- src: src/hotwell/simulator.py::Simulator.step -->

Two derived quantities are not instruments of their own. Shaft speed is
read off `frequency` (2-pole, 60 Hz = 3600 rpm). Saturation temperatures
follow from the pressures.

## Local indicators (read on rounds)

Gauge glasses on the drum, the hotwell and the deaerator. They are not
transmitters and do not appear in the observation: nothing reads them unless
asked (`Simulator.read_local`), as an operator reads them on rounds. Each
reading is the **true** level plus a reading error, rounded to the nearest
half inch, so an instrument fault never reaches it: a gauge glass that
disagrees with its transmitter points at the transmitter, and one that agrees
points at the plant. The drum glass shows the collapsed level, the same
quantity the drum-level transmitter is calibrated to. A level beyond the
visible range reads off scale (above or below the glass). Each glass draws its
reading error from its own random stream, one draw per reading, so a run and
its fault-free twin read at the same times share every reading error.
<!-- src: src/hotwell/local.py::LocalIndicators.read -->

<!-- BEGIN GENERATED: local -->
| Indicator | Reads | True value (`Aux`) | Visible range | Resolution | Reading error (1 sigma) |
|---|---|---|---|---|---|
| `drum_glass` | drum gauge glass, level rel. NWL | `drum_level_collapsed` | -0.5 m … 0.5 m | 0.5 in | 0.25 in |
| `hotwell_glass` | hotwell gauge glass, level rel. nominal | `hw_level_rel` | -1 m … 1.5 m | 0.5 in | 0.25 in |
| `da_glass` | deaerator gauge glass, level rel. nominal | `da_level_rel` | -2.5 m … 1 m | 0.5 in | 0.25 in |
<!-- END GENERATED: local -->

## Status lamps (always truthful)

| Indication | Meaning |
|---|---|
| `cp1_running`, `cp2_running`, `fp1_running`, `fp2_running` | pump running (a starting pump reads running once it reaches 95 % speed) |
| `cp1_tripped`, `cp2_tripped`, `fp1_tripped`, `fp2_tripped` | pump tripped (by protection, overload or a dead bus) |
| `mft` | master fuel trip latched |
| `turbine_trip` | turbine tripped (throttle shut, breaker open) |
| `safety_valve_open` | drum safety valve lifted |
| `nonvital_connected` | non-vital load block on the bus |
| `breaker_closed` | generator breaker closed (bus alive) |
<!-- src: src/hotwell/simulator.py::Simulator._indications -->
<!-- src: src/hotwell/simulator.py::Simulator._event_layer -->

Lamps are never faulted. If an instrument disagrees with a lamp, believe the
lamp.
