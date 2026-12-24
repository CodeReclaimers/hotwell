"""Optional solar field on the bus (docs/design/solar-battery-stage1.md).

Configured by the top-level `solar:` section; absent or `enabled: false` is the
plant without it. The field is a power source beside the generator:

    P_generator = load blocks + station service - P_solar

Sunlight. Clear-sky irradiance on level ground [W/m2] = 1050 * s**1.15, with s the
sine of the sun's elevation (latitude, day of year, solar clock time). It is
within 4 % of the Haurwitz (1945) clear-sky formula from 30 deg elevation to the
equinox noon sun. The light sensor reads clear sky * cloud factor.

Cloud factor c (1 = clear) = random factor * product of the scripted clouds.
- Random: 1 - depth / (1 + exp(-(u - threshold)/width)), with u a unit-variance
  Ornstein-Uhlenbeck process (exact at dt, correlation time tau) on stream
  `solar.cloud`, starting at u = 0. One draw per step whatever the depth, so a
  run and its fault twin have the same clouds.
- Scripted (`cloud` scenario event): falls to 1 - depth over ramp_s, holds for
  duration_s, returns over ramp_s. Overlapping clouds multiply.

Power. The array follows the cloud factor with a first-order lag tau_field,
because a cloud takes time to cross it. Available power = p_rated * min(1,
irradiance on the array / g_rated). The inverter holds the lower of that and the
operator's limit, and moves at most rate * p_rated per second. It follows the bus
frequency and disconnects when the bus dies.

Everything here advances once per step and is constant within it, like the load.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from math import cos, exp, isfinite, pi, radians, sin, sqrt

G_CLEAR = 1050.0    # [W/m2]
G_EXPONENT = 1.15


@dataclass(frozen=True)
class SolarParams:
    enabled: bool
    p_rated: float        # [W] AC
    g_rated: float        # [W/m2] irradiance giving p_rated
    latitude_deg: float
    day_of_year: int
    tau_field: float      # [s]
    rate: float           # [1/s] of p_rated
    cloud_depth: float    # random clouds: fraction of light lost under full cloud
    cloud_tau: float      # [s]
    cloud_threshold: float  # u above this is mostly cloud
    cloud_width: float

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise ValueError(f"solar.enabled must be true or false, got {self.enabled!r}")
        for f in fields(self):
            v = getattr(self, f.name)
            if f.name != "enabled" and (isinstance(v, bool) or not isinstance(v, (int, float))
                                        or not isfinite(v)):
                raise ValueError(f"solar.{f.name} must be a finite number, got {v!r}")
        for name in ("g_rated", "tau_field", "rate", "cloud_tau", "cloud_width"):
            if not getattr(self, name) > 0.0:
                raise ValueError(f"solar.{name} must be > 0, got {getattr(self, name)!r}")
        for name, lo, hi in (("p_rated", 0.0, float("inf")), ("latitude_deg", -90.0, 90.0),
                             ("day_of_year", 1, 366), ("cloud_depth", 0.0, 1.0)):
            if not lo <= getattr(self, name) <= hi:
                raise ValueError(f"solar.{name} must be in [{lo}, {hi}], "
                                 f"got {getattr(self, name)!r}")

    @classmethod
    def from_config(cls, d: dict) -> SolarParams:
        d = dict(d)
        clouds = d.pop("random_clouds")
        return cls(**d, **{f"cloud_{k}": v for k, v in clouds.items()})


def clear_sky_irradiance(p: SolarParams, hour: float) -> float:
    """[W/m2] at solar clock time `hour`."""
    lat = radians(p.latitude_deg)
    dec = radians(23.45) * sin(2.0 * pi * (284 + p.day_of_year) / 365.0)
    s = sin(lat) * sin(dec) + cos(lat) * cos(dec) * cos((hour - 12.0) * pi / 12.0)
    return G_CLEAR * s ** G_EXPONENT if s > 0.0 else 0.0


@dataclass
class _Cloud:
    depth: float
    n_ramp: int
    n_hold: int
    k: int = 0

    def factor(self) -> float:
        k, r, h = self.k, self.n_ramp, self.n_hold
        if k < r:
            x = k / r
        elif k <= r + h:
            x = 1.0
        else:
            x = 1.0 - (k - r - h) / r if r else 0.0
        return 1.0 - self.depth * max(0.0, x)

    def over(self) -> bool:
        return self.k >= 2 * self.n_ramp + self.n_hold and self.k > self.n_hold


class SolarField:
    def __init__(self, p: SolarParams, streams, dt: float) -> None:
        self.p, self.dt = p, dt
        self._gen = streams.stream("solar.cloud")
        self._a = exp(-dt / p.cloud_tau)
        self._b = sqrt(1.0 - self._a ** 2)
        self._af = exp(-dt / p.tau_field)
        self.reset(0.0)

    def _random_factor(self) -> float:
        p = self.p
        if p.cloud_depth == 0.0:
            return 1.0
        x = (self._u - p.cloud_threshold) / p.cloud_width
        x = max(-60.0, min(60.0, x))
        return 1.0 - p.cloud_depth / (1.0 + exp(-x))

    def reset(self, hour: float) -> None:
        """Steady at `hour`: no scripted cloud, power at what is available."""
        self._u = 0.0
        self.clouds: list[_Cloud] = []
        self.cloud = self.cloud_field = self._random_factor()
        self._light(hour)
        self.power = self.available

    def _light(self, hour: float) -> None:
        clear = clear_sky_irradiance(self.p, hour)
        self.sunlight = clear * self.cloud                       # [W/m2], light sensor
        self.available = self.p.p_rated * min(1.0, clear * self.cloud_field / self.p.g_rated)

    def add_cloud(self, depth: float, ramp_s: float, duration_s: float) -> None:
        self.clouds.append(_Cloud(depth, round(ramp_s / self.dt), round(duration_s / self.dt)))

    def advance(self, hour: float, limit: float, factor: float = 1.0) -> None:
        """One step to clock time `hour`; limit [W], 0 when disconnected; factor < 1:
        part of the field is lost."""
        self._u = self._a * self._u + self._b * float(self._gen.normal())
        c = self._random_factor()
        for cl in self.clouds:
            cl.k += 1
            c *= cl.factor()
        self.clouds = [cl for cl in self.clouds if not cl.over()]
        self.cloud = c
        self.cloud_field = c + self._af * (self.cloud_field - c)
        self._light(hour)
        target = min(self.available * factor, limit)
        step = self.p.rate * self.p.p_rated * self.dt
        self.power += max(-step, min(step, target - self.power))

    def trip(self) -> None:
        self.power = 0.0
