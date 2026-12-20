"""Discrete-time PI controller with output limits and back-calculation anti-windup.

Runs at the simulation step rate (20 Hz). No derivative term (plan section 6).
Each controller has auto | manual mode; in manual the operator command passes
through and the integrator tracks for bumpless return to auto.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PIParams:
    kp: float      # proportional gain [output units / PV units]
    ki: float      # integral gain [output units / (PV units * s)]
    lo: float      # output low limit
    hi: float      # output high limit
    t_track: float  # anti-windup tracking time [s]
    #: "backcalc" (default, all phase-1 loops): back-calculation tracking.
    #: "conditional" (0.4.0 M5b, hotwell makeup loop): no integration while
    #: the output is clamped and the error would drive it further into the
    #: limit (I frozen at hi, zeroed at lo; see PI). Back-calculation lets the integrator absorb -kp*e during a
    #: long saturation, so a loop that normally sits at a limit (makeup valve
    #: closed) kicks open when its error later shrinks (found by M5b gate G1).
    #: "Further into the limit" is the direction of the integrator increment
    #: ki*e, so a reverse-acting loop (ki < 0, the hotwell spill valve) freezes
    #: at lo with e > 0 and at hi with e < 0.
    anti_windup: str = "backcalc"


class PI:
    """One PI loop. update() implements:

    u_raw = kp*e + I;  u = clamp(u_raw);  I += (ki*e + (u - u_raw)/t_track)*dt

    or, with anti_windup = "conditional": I += ki*e*dt unless the output is
    clamped at hi with d > 0 (then I is frozen) or at lo with d < 0 (then
    I = 0: a shut valve reopens at its setpoint), where d = e for ki >= 0 and
    d = -e for ki < 0 (reverse-acting), i.e. d has the sign of the increment
    ki*e. Through 0.4.1 I was frozen at lo as well.

    Manual mode tracks I = u - kp*e (bumpless return to auto), except on a
    "conditional" loop whose output is at a limit that kp*e alone would hold:
    there I = 0, so the loop comes back with its opening point at the setpoint.
    """

    def __init__(self, params: PIParams, sp: float) -> None:
        self.p = params
        self.sp = sp            # setpoint [PV units]
        self.integ = 0.0        # integrator state [output units]
        self.mode = "auto"      # "auto" | "manual"
        self.manual_cmd = 0.0   # manual output [output units]
        self.output = 0.0       # last output

    def initialize(self, output: float, pv: float) -> None:
        """Bumpless start: integrator set so current output holds at current PV."""
        e = self.sp - pv
        self.integ = output - self.p.kp * e
        self.output = output
        self.manual_cmd = output

    def update(self, pv: float, dt: float) -> float:
        """Advance one step against measured pv; returns actuator command."""
        e = self.sp - pv
        if self.mode == "manual":
            u = self.manual_cmd
            if u < self.p.lo:
                u = self.p.lo
            elif u > self.p.hi:
                u = self.p.hi
            # track so a return to auto is bumpless
            self.integ = u - self.p.kp * e
            if self.p.anti_windup == "conditional":
                # A valve held AT a limit that the proportional term alone
                # would also hold there: I = 0, not -kp*e. Auto would freeze
                # the tracked value (the output is clamped and the error
                # drives it further in), which moves the valve's opening
                # point from the setpoint to wherever the PV was at the
                # return to auto. The output is the same either way.
                up = self.p.kp * e
                if (u <= self.p.lo and up <= self.p.lo) or (u >= self.p.hi and up >= self.p.hi):
                    self.integ = 0.0
            self.output = u
            return u
        u_raw = self.p.kp * e + self.integ
        u = u_raw
        if u < self.p.lo:
            u = self.p.lo
        elif u > self.p.hi:
            u = self.p.hi
        if self.p.anti_windup == "conditional":
            # d: direction the integrator would move (sign of ki*e, without
            # forming the product, so ki >= 0 compares e itself as before)
            d = -e if self.p.ki < 0.0 else e
            if u_raw <= self.p.lo and d < 0.0:
                # Shut, and the error holds it shut: I = 0, so the valve next
                # opens AT the setpoint. Left frozen, I kept the value it had
                # when the valve shut and moved the opening point by I/kp
                # (a little after ordinary regulation, by the whole distance
                # to the setpoint after a bumpless return from a part-open
                # manual command). The output is lo either way.
                self.integ = 0.0
            elif not (u_raw >= self.p.hi and d > 0.0):
                self.integ += self.p.ki * e * dt
        else:
            self.integ += (self.p.ki * e + (u - u_raw) / self.p.t_track) * dt
        self.output = u
        return u
