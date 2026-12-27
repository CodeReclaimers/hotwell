"""Scenario loading and event application (plan section 9).

Event types: trip_pump, inhibit_start, sensor_fault, set_air_ingress, action,
set_load (load-block demand step — needed by the load_step canonical scenario;
minimal extension recorded in HANDOFF).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np
import yaml

from hotwell import data
from hotwell.faults import PLANT_FAULT_TYPES, check_plant_fault
from hotwell.sensors import SENSOR_FAULT_KINDS, SensorFault, known_instruments

EVENT_TYPES = {"trip_pump", "inhibit_start", "sensor_fault", "set_air_ingress",
               "action", "set_load", "cloud", "trip_battery",
               "trip_reboiler"} | PLANT_FAULT_TYPES  # 0.4.0 M5


@dataclass(frozen=True)
class ScenarioEvent:
    t: float           # [s]
    type: str
    params: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Scenario:
    name: str
    seed: int
    load_mw: float
    mode: str
    events: tuple[ScenarioEvent, ...]
    max_t: float
    start_hour: float = 0.0    # clock time at t = 0 [h], 0 = midnight
    #: ((hour, MW), ...) from hour 0 to 24, linear between points: the load on the
    #: bus, station service included. Repeats daily; the non-vital block follows it.
    daily_load: tuple[tuple[float, float], ...] = ()
    #: ((hour, degC), ...), same form: outdoor temperature, which sets the heat demand
    #: on the optional reboiler. Empty: the configuration's constant temperature.
    daily_outdoor: tuple[tuple[float, float], ...] = ()

    def load_at(self, hour: float) -> float:
        """Daily load [MW] at clock time `hour`."""
        hs, mws = zip(*self.daily_load, strict=True)
        return float(np.interp(hour % 24.0, hs, mws))

    def outdoor_at(self, hour: float) -> float:
        """Outdoor temperature [K] at clock time `hour`."""
        hs, cs = zip(*self.daily_outdoor, strict=True)
        return float(np.interp(hour % 24.0, hs, cs)) + 273.15


def _check_cloud(scenario: str, p: dict) -> None:
    """A cloud over the optional solar field; whether this plant has one is
    checked by the Simulator."""
    where = f"{scenario}: cloud"
    missing = [k for k in ("depth", "ramp_s", "duration_s") if k not in p]
    if missing:
        raise ValueError(f"{where}: missing {missing}")
    if not 0.0 <= float(p["depth"]) <= 1.0:
        raise ValueError(f"{where}: depth must be in [0, 1], got {p['depth']}")
    if float(p["ramp_s"]) < 0.0 or float(p["duration_s"]) < 0.0:
        raise ValueError(f"{where}: ramp_s and duration_s must be >= 0")


def _daily_curve(where: str, rows, what: str) -> tuple[tuple[float, float], ...]:
    pts = tuple((float(h), float(v)) for h, v in rows)
    hs = [h for h, _ in pts]
    if len(pts) < 2 or hs[0] != 0.0 or hs[-1] != 24.0:
        raise ValueError(f"{where}: hours must run from 0 to 24")
    if any(b <= a for a, b in zip(hs, hs[1:], strict=False)):
        raise ValueError(f"{where}: hours must be increasing")
    if pts[0][1] != pts[-1][1]:
        raise ValueError(f"{where}: the {what} at 24 h must equal the {what} at midnight (0 h)")
    return pts


def _daily_load(scenario: str, rows, events) -> tuple[tuple[float, float], ...]:
    where = f"{scenario}: daily_load"
    pts = _daily_curve(where, rows, "load")
    check_daily_load_events(scenario, events)
    return pts


def check_daily_load_events(scenario: str, events) -> None:
    """The events a scenario with a daily load must not have."""
    if any(e.type == "set_load" and e.params.get("target") == "nonvital" for e in events):
        raise ValueError(f"{scenario}: daily_load: cannot be combined with set_load on the "
                         "non-vital block")


def _check_sensor_fault(scenario: str, p: dict) -> None:
    """Fail at load time, not mid-run, on a malformed sensor_fault (0.4.0).
    Whether this plant has the instrument is checked by the Simulator."""
    where = f"{scenario}: sensor_fault"
    if p.get("target") not in known_instruments():
        raise ValueError(f"{where}: unknown target instrument {p.get('target')!r}")
    kind = p.get("kind")
    if kind not in SENSOR_FAULT_KINDS:
        raise ValueError(f"{where}: unknown kind {kind!r}")
    missing = [k for k in SENSOR_FAULT_KINDS[kind] if k not in p]
    if missing:
        raise ValueError(f"{where} kind {kind!r}: missing {missing}")
    # constructing the fault runs its own range checks (tau_s > 0, factor >= 0)
    SensorFault(kind=kind, **{k: float(p[k]) for k in
                              ("bias", "rate", "max_bias", "tau_s", "factor") if k in p})


def _check_set_load(scenario: str, p: dict) -> None:
    """0.4.0: target block, p0 >= 0, optional ramp_s >= 0."""
    if p.get("target") not in ("vital", "nonvital"):
        raise ValueError(f"{scenario}: set_load target must be vital|nonvital, "
                         f"got {p.get('target')!r}")
    if float(p["p0"]) < 0.0 or float(p.get("ramp_s", 0.0)) < 0.0:
        raise ValueError(f"{scenario}: set_load needs p0 >= 0 and ramp_s >= 0")


def check_event(scenario: str, etype: str, params: dict) -> None:
    """Raise ValueError on an unknown type or bad parameters. What depends on the
    plant (its instruments and optional equipment) is checked by the Simulator."""
    if etype not in EVENT_TYPES:
        raise ValueError(f"{scenario}: unknown event type {etype!r}")
    if etype == "sensor_fault":
        _check_sensor_fault(scenario, params)
    elif etype == "set_load":
        _check_set_load(scenario, params)
    elif etype == "cloud":
        _check_cloud(scenario, params)
    elif etype in PLANT_FAULT_TYPES:
        check_plant_fault(scenario, etype, params)


def load_scenario(path: data.Resource) -> Scenario:
    """Parse and validate a scenario YAML (filesystem path or packaged resource)."""
    raw = yaml.safe_load(data.read_text(path))
    events = []
    for row in raw.get("events", ()):
        etype = row["type"]
        params = {k: v for k, v in row.items() if k not in ("t", "type")}
        check_event(raw["name"], etype, params)
        events.append(ScenarioEvent(t=float(row["t"]), type=etype, params=params))
    events.sort(key=lambda e: e.t)
    init = raw.get("init", {})
    start_hour = float(init.get("start_hour", 0.0))
    if not 0.0 <= start_hour < 24.0:
        raise ValueError(f"{raw['name']}: start_hour must be in [0, 24), got {start_hour}")
    daily = (_daily_load(raw["name"], raw["daily_load"], events) if "daily_load" in raw else ())
    sc = Scenario(
        name=raw["name"],
        seed=int(raw.get("seed", 0)),
        load_mw=float(init["load_mw"]) if not daily else 0.0,
        mode=init.get("mode", "islanded"),
        events=tuple(events),
        max_t=float(raw["end"]["max_t"]),
        start_hour=start_hour,
        daily_load=daily,
        daily_outdoor=(_daily_curve(f"{raw['name']}: daily_outdoor", raw["daily_outdoor"],
                                    "temperature") if "daily_outdoor" in raw else ()),
    )
    if daily:
        mw = sc.load_at(start_hour)
        if "load_mw" in init and abs(float(init["load_mw"]) - mw) > 1e-9:
            raise ValueError(f"{raw['name']}: load_mw {init['load_mw']} differs from the "
                             f"daily_load at the start ({mw:g} MW); leave it out")
        sc = replace(sc, load_mw=mw)
    return sc
