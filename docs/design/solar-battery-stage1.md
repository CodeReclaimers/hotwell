# Design note: solar and battery beside the turbine (stage 1)

Status: reviewed by Alan, 2026-12-24. Progress is in the daily logs.
Figures come from `scripts/solar_battery_sizing.py` unless marked as proposed.

## Purpose

Give the operator a plan to make that changes through the day: when to charge,
when to discharge, and how hard to run the boiler.

Decided by Alan (2026-12-24):
- the battery is sized to move energy over hours;
- an automatic controller runs it, and the operator can take manual control;
- clouds can be scripted or random.

Out of scope: running the bus from the battery after a turbine trip (stage 2),
a steam bypass, and tripping the turbine on a fuel trip. In stage 1 a dead bus
also disconnects the solar field and the battery.

## Proposed sizes

| Item | Value | Reason |
|---|---|---|
| Solar | 24 MW AC | At noon it takes the proposed load down to 32 MW, below the 36 MW lowest load the plant is tested at. So the operator must charge the battery or limit the solar output. |
| Battery power | 20 MW, charge or discharge | Covers most of a sudden solar loss |
| Battery energy | 80 MWh, used from 10 % to 90 % (64 MWh) | 4 h at full power |
| Losses | 5 % each way | About 90 % returned; proposed typical value, not from a data sheet |
| Load | 40 MW at 04:00, 56 MW by day, 66 MW from 18:30 to 21:00 | Stays in the tested 36 to 66 MW range, so the turbine alone can carry the peak without the battery (a sudden loss is another matter, see Known limits) |

**Effect over one day** (static balance, load and sun known in advance, so this
is the best case):

| Sky | Battery | Generator range |
|---|---|---|
| Clear | none | 32.0 to 66.0 MW |
| Clear | 12 MW / 48 MWh | 41.1 to 56.8 MW |
| Clear | **20 MW / 80 MWh** | **43.3 to 52.5 MW** |
| Clear | 20 MW / 120 MWh | 45.6 to 48.1 MW |
| Dull (25 % sun) | 20 MW / 80 MWh | 50.9 to 53.3 MW |

120 MWh nearly flattens the day and leaves little to decide. 80 MWh leaves a
9 MW swing on a clear day, and the best plan depends on the weather.

**Effect of a cloud on the plant as it is now.** Losing solar power looks to the
generator like gaining load, so this was run with the present model. There is no
battery and the operator does nothing. Ramps of 30, 60 and 180 s:

| Solar lost, from 36 MW | Lowest frequency | Result |
|---|---|---|
| 12 MW | 59.21 to 59.35 Hz | low-frequency alarm |
| 18 MW | 58.79 to 59.02 Hz | alarm; load shed in the simple drum model at 30 s only |
| 24 MW | 58.73 to 58.79 Hz | load shed in all six runs; safety valve lifts; low-low drum level in the detailed model |

Solar returning (18 MW regained, from 60 MW) takes the frequency to about
61.0 Hz, and the safety valve lifts at 30 and 60 s but not at 180 s. So at 24 MW
of solar the battery is needed to ride through a large cloud.

**Update, step 2 (solar field built).** Those runs had no delay for the cloud to
cross the array. With the 60 s crossing time, losing all 24 MW brings the lowest
frequency to 58.84 Hz (simple drum model, no shed) and 58.79 Hz (detailed, load
shed). The shed setpoint is 58.8 Hz, so the plant is at the limit and the
conclusion stands.

## Model

Power balance on the generator:

    P_gen = load + station service - P_solar - P_battery

`P_battery` is positive when discharging. The boiler and turbine equations do
not change.

- **Solar.** Clear-sky curve from latitude, day of year and clock time, times a
  cloud factor, limited by the operator's solar limit.
- **Clouds.** A slow random factor (its own random stream, one draw per step),
  multiplied by a scripted factor. A scripted cloud is fully given in the scenario
  file (start, depth, ramp, duration), so it replays exactly. The field responds over about 60 s
  because a cloud takes time to cross it. No randomness unless configured.
- **Battery.** Power is constant within a step, so stored energy is integrated
  exactly outside the plant's state vector (the state hash does not cover it, the
  observation hash does). Charging adds 95 % of the bus power;
  discharging draws the bus power divided by 0.95. Inverter lag 0.5 s. It stops
  charging at 90 % and discharging at 10 %; over the last 2 % the power fades out,
  so it never stops abruptly. No ageing, temperature or
  self-discharge.
- **Clock.** Scenarios get a start hour, default 0 (midnight). Elapsed time `t`
  keeps its meaning. Latitude and day of year are fixed in the configuration and
  stated in the manual.

## Control

- **Automatic.** The operator sets a target for **generator output** (MW). The
  controller sets battery power to the present battery power plus the difference
  between measured generator output and target, within the power and charge
  limits. The working target moves at 6 MW per minute. One setting does both jobs: the battery absorbs clouds from second to
  second, and the operator moves energy by changing the target.
- **Manual.** The operator sets battery power directly. On the change to manual
  the battery holds its present power, with no jump.
- **At a limit** (full, empty or full power) the generator takes the rest and the
  governor responds as now.
- **With the governor.** The governor still controls frequency. If the generator
  target and the governor load reference differ, frequency settles off 60 Hz and
  the operator trims it (NOP-03). To check in tests: the two do not fight.

New operator actions: battery mode, generator target, manual battery power,
solar limit, connect/disconnect for each.

## Instruments and alarms

- New instruments: solar power, battery power, battery charge, bus load, sunlight.
- The sunlight instrument is a separate light sensor, not derived from the solar
  power. A cloud lowers both; a fault in the field lowers only the power.
- `mw_out` stays **generator** output. Today that equals the load; with this
  option it does not, hence the bus load instrument.
- New alarms: battery charge low and high, and generator output low.
  The last is at 34 MW: at 36 MW it would come and go whenever the load
  sits at the tested minimum.
- Faults: loss of part of the solar field (`solar_degrade`), reduced battery
  power (`battery_power_loss`), reduced battery capacity (`battery_capacity_loss`),
  battery trip (`trip_battery`). The existing instrument faults apply
  to the new instruments.

## Keeping existing results unchanged

- Off by default, like the economizer. When off: no new states, instruments,
  alarms or indications, so plant and observation hashes stay the same.
- This needs the instrument list to depend on the configuration. It is one fixed
  list today (`OBSERVATION_SPEC`), used by the sensors, the observation hash and
  scenario checks. That change goes in first, on its own, with no change in
  behaviour.
- `OBSERVATION_SPEC` keeps its meaning (the plant without the option). A new
  function, `observation_spec(cfg)`, gives the list for a configuration.
- New random stream numbers are appended; none are reused.

## Tests

1. Hashes unchanged with the option off.
2. Energy balance of the battery closes, including losses.
3. Charge and power limits hold, and there is no jump from automatic to manual.
4. A 24 MW cloud with the battery in automatic does not shed load, in both models.
5. The same cloud with the battery empty behaves like the table above.
6. Losing the battery at full charge and at full discharge: measure and report.
7. A fault run and its fault-free twin draw the same clouds.
8. A 24 h run with solar, clouds and an operator plan: no trips.

## Order of work

1. Instrument list per configuration (structural only).
2. Solar, clouds, clock and daily load.
3. Battery, controller and operator actions.
4. Alarms, faults, procedure for daily planning, manual pages.

## Known limits

- The bus has one frequency, the turbine's. The inverters follow it.
- The battery does not respond to frequency directly in stage 1, only to
  generator output.
- **Losing the battery while it discharges can shed load** (measured,
  `scripts/solar_day.py loss`). Up to 12 MW is ridden through in both drum
  models, 14 MW sheds load in the simple one, and 16 MW and more in both; the
  detailed model then trips on low-low drum level. The step is instant, unlike the
  ramps above, so the limit is lower. Losing it while charging, up to 20 MW, only
  raises the frequency (61.9 Hz) and may lift the safety valve. An operator who
  wants to survive the loss keeps discharge at 12 MW or less.
- Load and sun swings move water between the drum and the hotwell, which can
  hide or imitate a small leak.

## Effect on the benchmark

From the benchmark session, 2026-12-24. The first two points come from its
reading of the benchmark code, the rest are its opinion.

- The benchmark reads `OBSERVATION_SPEC` as one fixed list in many places, so
  adding instruments to it breaks the benchmark. `observation_spec(cfg)` avoids
  that.
- Its check for faults that look like a leak fits a steady trend to the hotwell
  level. Solar and load swings break that fit, and the check would then report
  leaks as easier to tell apart than they are. It has to compare with the
  fault-free twin run instead.
- Leave the option out of benchmark 0.3 and use it in 0.4, so that a change in
  difficulty has one cause.
- Small leaks (about 0.1 kg/s) will be hard to identify on cloudy days. Solar
  power, battery power, battery charge and bus load should always be in the
  data, and the gauge-glass readings help most.
- Random clouds come from hotwell's own stream; the benchmark schedules large
  clouds as scripted events.

| Fault | Can it be identified? |
|---|---|
| Battery trip | Easily: a lamp and a step of up to 20 MW |
| Part of the solar field lost | Yes, by comparing with the sunlight instrument |
| Reduced battery power | Only when more than the reduced limit is asked for |
| Reduced capacity, or charge instrument drift | Hard to tell apart; needs battery power added up over time |

## Decisions (Alan, 2026-12-24)

- The sizes and the daily load curve are accepted.
- In automatic, the operator sets the generator output.
- The option stays out of benchmark 0.3 and goes into 0.4.
