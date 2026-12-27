"""Speed control of the steam-driven feed pump (components/steam_pump.py).

Pump speed, as sensed -> control valve. The setpoint moves towards the operator's
speed at `ramp`, from the present speed at a start, so a start is gradual. Out of
service the controller waits at zero output.
"""
from __future__ import annotations

from hotwell.control.pid import PI, PIParams


class SpeedController:
    def __init__(self, pi: PIParams, target: float, ramp: float) -> None:
        self.pi = PI(pi, 0.0)
        self.target0 = target
        self.ramp = ramp        # [1/s] of rated speed
        self.reset()

    def reset(self) -> None:
        self.target = self.target0   # operator's speed, fraction of rated
        self.pi.sp = self.pi.integ = self.pi.output = self.pi.manual_cmd = 0.0
        self.pi.mode = "auto"

    def update(self, speed: float, dt: float, in_service: bool) -> float:
        """Control valve command."""
        pi = self.pi
        if not in_service:
            pi.sp, pi.output = speed, 0.0
            pi.integ = 0.0
            return 0.0
        if pi.mode == "manual":
            pi.sp = speed           # a return to auto starts from the present speed
        else:
            step = self.ramp * dt
            pi.sp += max(-step, min(step, self.target - pi.sp))
        return pi.update(speed, dt)
