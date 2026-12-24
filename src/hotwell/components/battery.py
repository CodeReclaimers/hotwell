"""Optional battery on the bus and its controller (docs/design/solar-battery-stage1.md).

Configured by the top-level `battery:` section, together with `solar:` (which
brings the bus load instrument; a solar field of 0 MW gives a battery alone).

    P_generator = load blocks + station service - P_solar - P_battery

P_battery > 0 discharges. Power is constant within a step, so the stored energy
is integrated exactly: discharging takes P/efficiency from the store, charging
adds |P|*efficiency. Charge stays between charge_min and charge_max; within
`fade` of a limit the available power falls linearly to zero, so the battery
never stops abruptly. The inverter follows its command with a lag `tau`, follows
the bus frequency, and disconnects when the bus dies.

Controller, on measured values:
- auto: command = battery power + (generator output - target), which is the
  power that brings the generator to the target. There is no integrator, so
  nothing winds up at a limit; there the generator takes the rest.
- manual: the operator's power.
Both settings move at `ramp` [W/s]. On a change to auto, and on connecting, the
moving target starts from the present generator output; on a change to manual the
power starts from its present value. So neither change makes a jump.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from math import exp, isfinite

J_PER_MWH = 3.6e9


@dataclass(frozen=True)
class BatteryParams:
    enabled: bool
    p_max: float        # [W] on the bus, charge or discharge
    energy_mwh: float   # nameplate
    charge_min: float   # [-] of nameplate
    charge_max: float
    charge_init: float
    efficiency: float   # [-] each way, battery and inverter
    fade: float         # [-] charge band next to a limit where power falls to zero
    tau: float          # [s] inverter lag
    ramp: float         # [W/s] target and manual power

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise ValueError(f"battery.enabled must be true or false, got {self.enabled!r}")
        for f in fields(self):
            v = getattr(self, f.name)
            if f.name != "enabled" and (isinstance(v, bool) or not isinstance(v, (int, float))
                                        or not isfinite(v)):
                raise ValueError(f"battery.{f.name} must be a finite number, got {v!r}")
        for name in ("p_max", "energy_mwh", "fade", "tau", "ramp"):
            if not getattr(self, name) > 0.0:
                raise ValueError(f"battery.{name} must be > 0, got {getattr(self, name)!r}")
        if not 0.0 < self.efficiency <= 1.0:
            raise ValueError(f"battery.efficiency must be in (0, 1], got {self.efficiency!r}")
        if not 0.0 <= self.charge_min < self.charge_max <= 1.0:
            raise ValueError("battery: need 0 <= charge_min < charge_max <= 1, got "
                             f"{self.charge_min!r}, {self.charge_max!r}")
        if not self.charge_min <= self.charge_init <= self.charge_max:
            raise ValueError("battery.charge_init must lie between charge_min and charge_max, "
                             f"got {self.charge_init!r}")

    @classmethod
    def from_config(cls, d: dict) -> BatteryParams:
        return cls(**d)


class Battery:
    """Store and inverter."""

    def __init__(self, p: BatteryParams, dt: float) -> None:
        self.p, self.dt = p, dt
        self._e_full = p.energy_mwh * J_PER_MWH
        self._e_rated = self._e_full
        self.p_max = p.p_max              # [W], lower with a fault
        self._k = 1.0 - exp(-dt / p.tau)
        self.reset()

    def reset(self) -> None:
        self.power = 0.0                                  # [W] on the bus, + = discharge
        self.energy = self.p.charge_init * self._e_full   # [J]

    @property
    def charge(self) -> float:
        return self.energy / self._e_full

    def set_health(self, power_factor: float, capacity_factor: float) -> None:
        """Faults: less power, or less energy held at the same charge fraction."""
        self.p_max = self.p.p_max * power_factor
        full = self._e_rated * capacity_factor
        if full != self._e_full:
            self.energy *= full / self._e_full
            self._e_full = full

    def limits(self) -> tuple[float, float]:
        """(most negative, most positive) bus power available now [W]."""
        p, c = self.p, self.charge
        down = min(1.0, max(0.0, (p.charge_max - c) / p.fade))
        up = min(1.0, max(0.0, (c - p.charge_min) / p.fade))
        return -self.p_max * down, self.p_max * up

    def step(self, command: float) -> None:
        lo, hi = self.limits()
        self.power += self._k * (min(hi, max(lo, command)) - self.power)
        self.power = min(hi, max(lo, self.power))
        eff = self.p.efficiency
        self.energy -= self.dt * (self.power / eff if self.power > 0.0 else self.power * eff)

    def trip(self) -> None:
        self.power = 0.0


class BatteryController:
    def __init__(self, p: BatteryParams, dt: float) -> None:
        self._dp = p.ramp * dt
        self.reset(0.0)

    def reset(self, generator_w: float) -> None:
        self.mode = "auto"
        self.target = self._target = generator_w   # operator's setting, moving value
        self.manual = self._manual = 0.0

    def set_mode(self, mode: str, generator_w: float, battery_w: float) -> None:
        if mode == self.mode:
            return
        self.mode = mode
        if mode == "auto":
            self._target = generator_w
        else:
            self.manual = self._manual = battery_w

    def connected(self, generator_w: float) -> None:
        """Start from no battery power."""
        self._target = generator_w
        self._manual = 0.0

    def _toward(self, x: float, goal: float) -> float:
        return x + max(-self._dp, min(self._dp, goal - x))

    def command(self, generator_w: float, battery_w: float) -> float:
        if self.mode == "manual":
            self._manual = self._toward(self._manual, self.manual)
            return self._manual
        self._target = self._toward(self._target, self.target)
        return battery_w + generator_w - self._target
