"""Local indicators: gauges an operator reads on rounds (2026-12-22, Alan).

A local indicator is not a transmitter. It reads the TRUE plant value, never an
instrument fault, so a disagreement between a logged reading and the recorded
transmitter is evidence of an instrument fault, and agreement is evidence of a
real change in the plant. Nothing reads them automatically: a caller (for
example a benchmark's rounds schedule) asks for a reading with
`Simulator.read_local(name)`, and when to read is the caller's choice.

A reading is the true value plus a reading error drawn from the indicator's own
random stream (`local.<name>`, `hotwell.rng`), rounded to the indicator's
resolution. Exactly one draw is taken per reading, whatever the plant state and
whether or not the reading is on scale, so a run and its fault-free twin that
read at the same times share every reading error. Beyond the visible range the
reading is off scale: `value` is None and `off_scale` says which end.

Reading never changes the plant state, the observation, or any other stream.
"""
from __future__ import annotations

from dataclasses import dataclass

from hotwell.rng import StreamBank


@dataclass(frozen=True)
class LocalIndicatorSpec:
    """One local indicator: name, the `Aux` field it reads, visible range [m]."""

    name: str
    truth: str          # field of hotwell.plant.Aux
    lo: float           # visible range, same reference as `truth` [m]
    hi: float
    description: str


#: Gauge glasses. The drum glass shows the collapsed level (water alone), so it
#: agrees with a healthy drum-level transmitter whatever `sensors.drum_level_reads`
#: says (no cold-water density offset is modelled). Visible ranges equal the
#: matching transmitter's range.
LOCAL_SPEC: tuple[LocalIndicatorSpec, ...] = (
    LocalIndicatorSpec("drum_glass", "drum_level_collapsed", -0.5, 0.5,
                       "drum gauge glass, level rel. NWL"),
    LocalIndicatorSpec("hotwell_glass", "hw_level_rel", -1.0, 1.5,
                       "hotwell gauge glass, level rel. nominal"),
    LocalIndicatorSpec("da_glass", "da_level_rel", -2.5, 1.0,
                       "deaerator gauge glass, level rel. nominal"),
)
_BY_NAME = {s.name: s for s in LOCAL_SPEC}


@dataclass(frozen=True)
class LocalReading:
    name: str
    t: float                    # simulation time of the reading [s]
    value: float | None         # [m], on the resolution grid; None when off scale
    off_scale: str | None       # "high" | "low" | None


class LocalIndicators:
    """Readings with resolution and reading error (`local_indicators` config)."""

    def __init__(self, cfg: dict | None, streams: StreamBank) -> None:
        cfg = cfg or {}
        unknown = set(cfg) - set(_BY_NAME)
        if unknown:
            raise ValueError(f"local_indicators: unknown {sorted(unknown)}; "
                             f"known {sorted(_BY_NAME)}")
        self.resolution: dict[str, float] = {}
        self.sigma: dict[str, float] = {}
        for s in LOCAL_SPEC:
            c = cfg.get(s.name, {})
            res, sig = float(c.get("resolution", 0.0127)), float(c.get("sigma", 0.00635))
            if not (res > 0.0 and sig >= 0.0):
                raise ValueError(f"local_indicators.{s.name}: resolution must be > 0 "
                                 f"and sigma >= 0, got {res}, {sig}")
            self.resolution[s.name], self.sigma[s.name] = res, sig
        self.streams = streams

    def read(self, name: str, aux, t: float) -> LocalReading:
        s = _BY_NAME.get(name)
        if s is None:
            raise KeyError(f"unknown local indicator {name!r}; known {sorted(_BY_NAME)}")
        e = float(self.streams.stream(f"local.{name}").standard_normal())  # one draw, always
        x = float(getattr(aux, s.truth)) + self.sigma[name] * e
        if x > s.hi:
            return LocalReading(name, t, None, "high")
        if x < s.lo:
            return LocalReading(name, t, None, "low")
        res = self.resolution[name]
        return LocalReading(name, t, round(x / res) * res, None)
