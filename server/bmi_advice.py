"""Read-only speed and mounting advice for a calibrated 24-place wheel."""
import math

from bmi_layout import CHANNELS
from p3cal import G

N = 24
WIDTH = 18
RESERVE = 1  # Additional engineering margin in degrees beyond measured spread.
MIN_STEP = 12
EPS = 1e-9


def _continuous(steps, upper, degrees_per_mm):
    """Minimum sum of squared shifts in mm by Dykstra projection onto 24 slabs."""
    if min(upper) < MIN_STEP or not N*MIN_STEP <= sum(steps) <= sum(upper)+EPS:
        return None
    x = [0.] * N
    dual = [0.] * N
    for _ in range(3000):
        change = 0.
        for i, s in enumerate(steps):
            j = (i+1) % N
            # New step = s + c·x. The projection correction is parallel to
            # the normal c = (-a, b), so only one scalar per edge is needed.
            a, b = degrees_per_mm[i], degrees_per_mm[j]
            norm2 = a*a + b*b
            t = s - a*x[i] + b*x[j] + dual[i]*norm2
            correction = (t - min(upper[i], max(MIN_STEP, t)))/norm2
            delta = correction - dual[i]
            dual[i] = correction
            x[i] += a*delta
            x[j] -= b*delta
            change = max(change, abs(delta)*max(a, b))
        if change < EPS:
            return x
    return None


def _moves(steps, spread, radii):
    """Resolve rounding jointly. Independent rounding can reopen the last seam."""
    upper = [WIDTH-RESERVE-d for d in spread]
    scale = [math.degrees(1/r) for r in radii]
    ideal = _continuous(steps, upper, scale)
    if ideal is None:
        return None

    def valid(i, left, right):
        step = steps[i] + (scale[(i+1) % N]*right - scale[i]*left)/10
        return MIN_STEP-EPS <= step <= upper[i]+EPS

    # Candidate displacements are in tenths of a millimetre. Keep the cheapest
    # path ending at each candidate, then enforce 24 -> 1 before choosing.
    for pad in (0, 1, 2):
        choices = [range(math.floor(v*10)-pad, math.ceil(v*10)+pad+1) for v in ideal]
        closed = []
        for first in choices[0]:
            paths = {first: (first**2, [first])}
            for i in range(1, N):
                next_paths = {}
                for v in choices[i]:
                    options = [p for u, p in paths.items() if valid(i-1, u, v)]
                    if options:
                        cost, seq = min(options)
                        next_paths[v] = cost+v*v, seq+[v]
                paths = next_paths
            closed.extend(p for last, p in paths.items() if valid(N-1, last, first))
        if closed:
            return [v/10 for v in min(closed)[1]]
    return None


def _number(x, lo, hi):
    if type(x) not in (float, int) or not lo <= x <= hi:
        raise ValueError("Проверьте радиусы, углы и разброс в калибровке")
    return x


def _geometry(p):
    if (p["version"] != 2 or p["active"] or p["width_deg"] != WIDTH
            or p["fitted"] != N or p["positions"] != N or not p["group"]):
        raise ValueError("Нужен завершённый профиль всех 24 датчиков с общим временем")
    if p["direction"] not in ("from_supply", "to_supply"):
        raise ValueError("Нет направления прохода")
    sign = 1 if p["direction"] == "from_supply" else -1
    layout = p["layout"][::sign]
    keys = [(a, ch) for a, ch, _ in layout]
    if (len(set(keys)) != N or [k for _, _, k in layout] != list(range(1, N+1))
            or len(p["sensors"]) != N or len(p["edges"]) != N):
        raise ValueError("Проверьте все 24 места на ободе")
    sensors = {(s["agent"], s["sensor"]): s for s in p["sensors"]}
    pairs = {(tuple(e["from"]), tuple(e["to"])): e for e in p["edges"]}
    radii, edges = [], []
    for i, key in enumerate(keys):
        s = sensors[key]
        if (s["state"] != "fit" or s["place"] != i+1 or not 1 <= key[1] <= 4
                or s["channel"] != CHANNELS[key[1]-1]):
            raise ValueError("Проверьте калибровку и физические места датчиков")
        radii.append(_number(s["model"]["r_mm"], 30, 1500))
        j = (i+1) % N
        # Always label the arc by physical places away from the supply.
        e = pairs[(key, keys[j])[::sign]]
        if e["state"] not in ("covered", "gap", "uncertain"):
            raise ValueError("Нужны измеренные шаги для всех 24 стыков")
        step = _number(e["step_deg"], .001, 180)
        spread = _number(e["spread_deg"], 0, 180)
        overlap = WIDTH - step
        reserve = overlap - spread
        if step >= WIDTH:
            status = "gap"
        elif e["state"] != "covered" or not MIN_STEP <= step <= 17.8 or step+spread >= WIDTH:
            status = "blocked"
        elif reserve < RESERVE-EPS:
            status = "tight"
        else:
            status = "ok"
        edges.append(dict(a=i+1, b=j+1, status=status, step_deg=step, spread_deg=spread,
                          overlap_deg=round(overlap, 6), reserve_deg=round(reserve, 6)))
    return keys, radii, edges


def recommend(profile):
    """Use a mapped profile, without changing any calibration or motor command."""
    try:
        keys, radii, edges = _geometry(profile)
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("Неполный профиль геометрии колеса") from exc
    steps = [e["step_deg"] for e in edges]
    spreads = [e["spread_deg"] for e in edges]
    closure = math.fsum(steps) - 360
    # Steps are medians rounded to .001°. A single turn must be compatible
    # with the observed intervals even before proposing any displacements.
    if abs(closure) > math.fsum(spreads) + N*.0005 + EPS:
        raise ValueError("Сумма шагов с учётом разброса не даёт 360°. Повторите калибровку")
    # Minimize sum((omega² * r_i / g - 1)²) at the top, equal weight per place.
    effective = math.fsum(r*r for r in radii) / math.fsum(radii)
    omega = math.sqrt(1000*G/effective)
    errors = [abs(r/effective - 1) for r in radii]
    shifts = _moves(steps, spreads, radii)
    moves = []
    for i, edge in enumerate(edges):
        edge["after_deg"] = None
        if shifts is None:
            continue
        j = (i+1) % N
        delta = math.degrees(shifts[j]/radii[j] - shifts[i]/radii[i])
        edge["after_deg"] = round(steps[i] + delta, 6)
        if shifts[i]:
            agent, ch = keys[i]
            moves.append(dict(place=i+1, agent=agent, channel=CHANNELS[ch-1], mm=shifts[i]))
    return dict(rpm=30*omega/math.pi, rms_g=math.sqrt(math.fsum(e*e for e in errors)/N),
                worst_g=max(errors), worst_place=1+errors.index(max(errors)),
                r_min_mm=min(radii), r_max_mm=max(radii),
                within_speed=6 <= omega <= 9.2, closure_deg=round(closure, 6),
                feasible=shifts is not None, ready=all(e["status"] in ("ok", "tight") for e in edges),
                edges=edges, moves=moves)
