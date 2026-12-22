"""Centrifugal pump units and the quasi-static path flow solve.

Pump head curve: h = H0*s^2 - K*q^2  [m], s = speed fraction, q = per-pump
volumetric flow [m3/s]. Spin-up/coast-down is a first-order lag on s. Two
identical pumps in parallel split flow by equal delivered head (closed form);
a stopped or deadheaded pump's branch carries zero flow (check valve).

Cavitation: while NPSH margin < 0, delivered head is degraded by the smooth
factor 1/(1 + (margin/0.5)^2). The factor uses the flow split computed from
undegraded curves within the same residual evaluation (documented
approximation; exact self-consistency is not needed at this fidelity).
"""
from __future__ import annotations

from dataclasses import dataclass
from math import sqrt

from hotwell.state import StateRegistry

G = 9.80665  # m/s^2

MODE_STOPPED = "stopped"
MODE_STARTING = "starting"
MODE_RUNNING = "running"
MODE_TRIPPED = "tripped"


@dataclass(frozen=True)
class PumpParams:
    q_rated: float   # rated volumetric flow [m3/s]
    h0: float        # shutoff head at s=1 [m]
    k: float         # curve coefficient [m/(m3/s)^2]
    tau: float       # spin-up/coast-down time constant [s]
    npsh_a: float    # NPSH required at zero flow [m]
    npsh_b: float    # NPSH required flow coefficient [m/(m3/s)^2]
    k_suction: float  # individual suction line friction head [m/(m3/s)^2]
    i_rated: float   # motor current at rated hydraulic power [A] (display proxy)
    rated_fraction: float = 1.0  # per-pump rated fraction of service flow
    #: Motor electrical draw at rated hydraulic power [W]. Feeds the bus as
    #: station-service load (0.3.0); 0 disables it (pre-0.3 behavior).
    p_motor_rated: float = 0.0


class PumpUnit:
    """One pump: continuous speed state + curve/NPSH helpers.

    Discrete mode lives in the simulator's Discrete container; this class
    only maps mode -> s_cmd and integrates the speed lag.
    """

    def __init__(self, name: str, params: PumpParams, reg: StateRegistry,
                 initial_s: float = 0.0) -> None:
        self.name = name
        self.p = params
        self.i_s = reg.register(f"{name}.s", initial_s, "-", 1.0)

    @staticmethod
    def s_cmd(mode: str) -> float:
        return 1.0 if mode in (MODE_STARTING, MODE_RUNNING) else 0.0

    def deriv(self, y: list[float], ydot: list[float], mode: str) -> None:
        ydot[self.i_s] = (self.s_cmd(mode) - y[self.i_s]) / self.p.tau

    def npsh_required(self, q: float) -> float:
        """NPSH required [m] at per-pump flow q [m3/s]."""
        return self.p.npsh_a + self.p.npsh_b * q * q


@dataclass(frozen=True)
class PathFlowResult:
    """Solved path flow and per-pump detail for one flow network path."""

    m_dot: float      # total mass flow [kg/s]
    q_total: float    # total volumetric flow [m3/s]
    q: tuple[float, float]        # per-pump volumetric flow [m3/s]
    head: float       # common delivered pump head [m]
    margin: tuple[float, float]   # per-pump NPSH margin [m]
    cav: tuple[float, float]      # per-pump head degradation factor [-]


def _split(a1: float, b1: float, a2: float, b2: float, q_tot: float) -> tuple[float, float]:
    """Split q_tot between parallel pumps with head curves a_i - b_i q^2 at
    equal delivered head; branches clamp at zero flow (check valves)."""
    if q_tot <= 0.0:
        return 0.0, 0.0
    if a2 <= 0.0:
        return q_tot, 0.0
    if a1 <= 0.0:
        return 0.0, q_tot
    db = b1 - b2
    if abs(db) < 1e-9 * max(b1, b2):
        # equal resistance: a1 - b q1^2 = a2 - b (Q-q1)^2
        q1 = 0.5 * (q_tot + (a1 - a2) / (b1 * q_tot))
    else:
        # (b1-b2) q1^2 + 2 b2 Q q1 - (b2 Q^2 + a1 - a2) = 0
        disc = b2 * b2 * q_tot * q_tot + db * (b2 * q_tot * q_tot + a1 - a2)
        if disc < 0.0:
            disc = 0.0
        q1 = (-b2 * q_tot + sqrt(disc)) / db
    if q1 < 0.0:
        q1 = 0.0
    elif q1 > q_tot:
        q1 = q_tot
    return q1, q_tot - q1


def solve_path_flow(
    pumps: tuple[PumpUnit, PumpUnit],
    speeds: tuple[float, float],
    p_supply: float,     # upstream reservoir pressure incl. its elevation term [Pa]
    p_demand: float,     # downstream pressure incl. its elevation term [Pa]
    suction_head: float,  # static + level head above pump suction [m]
    p_vap_margin: float,  # (p_reservoir - p_vap)/(rho g) [m]; 0 for saturated source
    rho: float,          # liquid density [kg/m3]
    k_line: float,       # discharge line friction [Pa/(m3/s)^2]
    cv: float,           # downstream valve coefficient [kg/(s*Pa^0.5)]
    x_valve: float,      # downstream valve position [-]
    q_warm: float,       # warm-start total flow [m3/s]
    head_factors: tuple[float, float] = (1.0, 1.0),  # 0.4.0 M5 pump_degrade, H0*f
) -> PathFlowResult:
    """Solve the quasi-static path flow (scalar root in total flow Q).

    Residual: p_supply + rho*g*head_pump(Q) - k_line*Q^2 - dp_valve(Q) - p_demand,
    monotone decreasing in Q => unique root; bisection-safeguarded secant,
    warm-started. Returns zero flow if the path cannot flow forward (check valve).
    """
    # Half of the simulator's run time is spent here, hence the pump parameters
    # read once and PumpUnit.npsh_required written out in detail().
    pg = rho * G
    x_eff = x_valve if x_valve > 1e-4 else 1e-4
    rv = rho / (cv * x_eff)  # dp_valve = (rv*Q)^2
    rv2 = rv * rv
    pp0 = pumps[0].p
    pp1 = pumps[1].p
    s1, s2 = speeds
    a1u = pp0.h0 * head_factors[0] * s1 * s1
    a2u = pp1.h0 * head_factors[1] * s2 * s2
    k0 = pp0.k
    k1 = pp1.k
    ks0 = pp0.k_suction
    ks1 = pp1.k_suction
    na0, nb0 = pp0.npsh_a, pp0.npsh_b
    na1, nb1 = pp1.npsh_a, pp1.npsh_b

    def detail(q_tot: float) -> tuple[float, float, float, float, float, float, float]:
        q1, q2 = _split(a1u, k0, a2u, k1, q_tot)
        m1 = p_vap_margin + suction_head - ks0 * q1 * q1 - (na0 + nb0 * q1 * q1)
        m2 = p_vap_margin + suction_head - ks1 * q2 * q2 - (na1 + nb1 * q2 * q2)
        # head degradation: 1 above margin 0, falling smoothly below (C1 at 0)
        if m1 >= 0.0:
            c1 = 1.0
        else:
            r = m1 / 0.5
            c1 = 1.0 / (1.0 + r * r)
        if m2 >= 0.0:
            c2 = 1.0
        else:
            r = m2 / 0.5
            c2 = 1.0 / (1.0 + r * r)
        # degraded curves, re-split, common head
        a1, b1 = c1 * a1u, c1 * k0
        a2, b2 = c2 * a2u, c2 * k1
        # without cavitation the curves, and so the split, are unchanged
        if c1 != 1.0 or c2 != 1.0:
            q1, q2 = _split(a1, b1, a2, b2, q_tot)
        if q1 > 0.0:
            head = a1 - b1 * q1 * q1
        elif q2 > 0.0:
            head = a2 - b2 * q2 * q2
        else:
            head = max(a1, a2, 0.0)
        return head, q1, q2, m1, m2, c1, c2

    d = detail(0.0)
    r0 = p_supply + pg * d[0] - p_demand
    if r0 <= 0.0:
        head, q1, q2, m1, m2, c1, c2 = d
        return PathFlowResult(0.0, 0.0, (0.0, 0.0), head, (m1, m2), (c1, c2))

    q_hi = 3.0 * (pp0.q_rated + pp1.q_rated)
    lo, hi = 0.0, q_hi
    q = q_warm if 0.0 < q_warm < q_hi else 0.5 * q_hi
    d = detail(q)
    rq = p_supply + pg * d[0] - k_line * q * q - rv2 * q * q - p_demand
    # Converge on STEP SIZE to machine precision, not on a loose residual:
    # outer solvers (steady-state root, RK4 stages) probe this function with
    # tiny state perturbations, so the returned flow must be a smooth function
    # of the inputs — a warm-start-dependent early exit turns their finite
    # differences into noise (found via a near-null Jacobian column in the
    # steady-state solve).
    dq = 1e-7 * q_hi
    tol = 1e-13 * q_hi
    for _ in range(80):
        if rq > 0.0:
            lo = q
        else:
            hi = q
        qp = q + dq
        drdq = ((p_supply + pg * detail(qp)[0] - k_line * qp * qp - rv2 * qp * qp - p_demand)
                - rq) / dq
        if drdq < 0.0:
            q_new = q - rq / drdq
            # Converged. This must come before the bracket test: q was just made
            # a bracket end, so a correction too small to move it off that end
            # would fail the test and restart a bisection of the whole bracket.
            if abs(q_new - q) < tol:
                q = q_new
                d = detail(q)
                break
        else:
            q_new = 0.5 * (lo + hi)
        if not (lo < q_new < hi):
            q_new = 0.5 * (lo + hi)
        step = abs(q_new - q)
        q = q_new
        d = detail(q)
        rq = p_supply + pg * d[0] - k_line * q * q - rv2 * q * q - p_demand
        if step < tol:
            break
    head, q1, q2, m1, m2, c1, c2 = d
    return PathFlowResult(rho * q, q, (q1, q2), head, (m1, m2), (c1, c2))
