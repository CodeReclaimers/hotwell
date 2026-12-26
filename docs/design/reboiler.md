# Design note: reboiler for heating steam

Decided by Alan, 2026-12-26 (`PLAN-0.6.md`, item 2): heating steam only, 10 MW, drains to
the deaerator, a fixed supply of customer feedwater, and heat is cut before electricity.
Optional; off in the standard plant, whose results do not change.

## What it does

Main steam condenses inside tubes and boils separate water around them. The customer gets
that steam at 0.6 MPa (159 °C); it never mixes with the plant's own water. The condensed
main steam, the drains, goes to the deaerator.

| At full duty | Value |
|---|---|
| Heat to the customer | 10 MW, 3.99 kg/s of heating steam |
| Main steam | 4.945 kg/s, 6 % of rated turbine flow |
| Tube side | 0.868 MPa, 15 K hotter than the boiling side |
| Pegging steam saved by the hot drains | 0.58 kg/s |
| Firing | +10.0 MW at any load |
| Feed flow | +4.4 kg/s |

Measured by `tests/test_reboiler.py` and `tests/test_reboiler_plant.py`.

## Model

The equations are in `components/reboiler.py`. The choices behind them:

- **Supply valve choked.** Its flow follows position and drum pressure only, because the
  tube pressure is always below 0.55 of drum pressure.
- **No steam stored in the tubes.** Their time constant is a fraction of a second.
- **Tube pressure limited to 1.7 MPa** by the pressure-reducing station. When the surface
  cannot condense the flow, the flow falls. This also keeps every state inside the range
  of the steam properties (0.1 to 2.0 MPa).
- **Drain tank floods the tubes** above 0.8 m, so a blocked drain stops the heat by itself.
- **Boiling side:** constant water mass and one stored-heat state (18.7 MJ/K). A sudden
  loss of 10 MW moves its temperature by 0.53 K/s.
- **Customer:** takes the heat it asks for above 0.40 MPa, less below, nothing at 0.15 MPa.
- **Deaerator:** the drains reduce the pegging steam. If they bring more heat than the
  condensate can take (the condensate pumps have stopped), steam is vented to atmosphere.
  Both are in the mass and energy audits.
- **Sizes** (surface, stored heat, tank, valve times) are typical choices, not from a data
  sheet.

Left out: heat loss to the surroundings (with no demand and the valve shut, the pressure
stays where it is), heat stored in the drains, a vented tube-side gas film.

## Heat demand

Zero at 15 °C outdoors, 10 MW at -15 °C, linear between. The scenario gives the outdoor
temperature through the day (`daily_outdoor`, hours and °C, same form as `daily_load`);
otherwise it is constant at the configuration's value. Buildings follow the weather at
once; their own heat storage is not modelled.

## Trips, alarms, operation

The reboiler trips on high-high heating pressure (0.80 MPa), high-high drain tank level
(0.90 m), a dead bus, or by hand; its steam supply shuts and the rest of the plant runs on.
Both automatic trips read their own transmitter. Alarms, procedure NOP-06 and fault signs
are in manual chapter 10.

## Controls

- Heating pressure -> supply valve; drain tank level -> drain valve.
- **Heat before electricity:** the supply valve is limited in proportion as sensed drum
  pressure falls from 7.7 to 7.3 MPa, and is shut at 7.3, above the 7.2 MPa low alarm.
- **Operator's heat limit** in MW.
- Both limits act in manual too.
- Three-element drum level control counts the reboiler's main steam.

**Behaviour measured** (both drum models, 36 and 66 MW):

| Disturbance | Drum pressure | Drum level | Frequency | Heating pressure |
|---|---|---|---|---|
| all 10 MW lost at once | up to 8.23 MPa | within 26 mm | within 0.08 Hz | up to 0.653 MPa |
| all 10 MW gained at once | down to 7.74 MPa | within 26 mm | within 0.11 Hz | down to 0.550 MPa |

No alarm or trip in any of the eight runs.

A burner fault that grows over 10 minutes until 206.8 MW is available and 209.6 MW is
wanted (60 MW, simple drum model): with the limiter, drum pressure stays above 7.34 MPa,
heat falls to 7.1 MW and the generator carries 59.7 MW. Without it, pressure falls to
6.56 MPa and the generator is down to 13 MW.

**A cold day** (`scripts/cold_day.py`: -15 °C at 06:00, load up to 66 MW, noise, in 4 h
parts): heat 6.7 to 10.0 MW, heating pressure 0.595 to 0.605 MPa, feed valve at most 87 %
open, no alarm or trip in either drum model.

**Limit of "heat first".** An instant loss of the same size takes drum pressure to
6.78 MPa even with the heat fully cut, because the fire answers too slowly. Cutting heat
helps a shortage, not a sudden drop.
