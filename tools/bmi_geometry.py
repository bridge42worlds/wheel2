"""Read-only kinematic estimate from a saved, mapped BMI160 calibration."""
import argparse
import json
import math
from pathlib import Path


G = 9.80665


def band_deg(k, limit):
    """Full angular width with ideal specific force <= limit, both in g."""
    if limit <= abs(k-1):
        return 0.
    return math.degrees(4*math.asin(min(1., math.sqrt((limit**2-(k-1)**2)/(4*k)))))


def coverage_deg(centers, widths):
    """Length of the union, including intervals that cross 0 degrees."""
    intervals = []
    for c, w in zip(centers, widths):
        start = (c-w/2) % 360
        intervals.append((start, min(360, start+w)))
        if start+w > 360:
            intervals.append((0, start+w-360))
    total = end = 0.
    for a, b in sorted(intervals):
        total += max(0., b-max(a, end))
        end = max(end, b)
    return total


def estimate(profile, rpm):
    if not math.isfinite(rpm) or rpm <= 0:
        raise ValueError("Нужен положительный модуль скорости в об/мин")
    if profile.get("version") != 2 or profile.get("active") or profile.get("width_deg") != 18:
        raise ValueError("Нужна завершённая калибровка с картой и окном 18°")
    rows = {(s["agent"], s["sensor"]): s for s in profile["sensors"]}
    edges = {(tuple(e["from"]), tuple(e["to"])): e for e in profile["edges"]}
    keys = [(a, ch) for a, ch, _ in profile["layout"]]
    if (len(keys) != 24 or len(set(keys)) != 24 or len(edges) != 24
            or len(rows) != 24 or not profile["group"]):
        raise ValueError("Нужны все 24 позиции и общее время")
    if ({s["place"] for s in rows.values()} != set(range(1, 25))
            or any(rows[a, ch]["place"] != place for a, ch, place in profile["layout"])):
        raise ValueError("Места датчиков не совпадают с картой")
    pairs = list(zip(keys, keys[1:]+keys[:1]))
    steps, radii, places, margins = [], [], [], []
    for a, b in pairs:
        s, edge = rows[a], edges[a, b]
        if s["state"] != "fit" or edge["state"] not in ("covered", "uncertain", "gap"):
            raise ValueError("Проверьте калибровку и порядок мест")
        step, spread, radius = edge["step_deg"], edge["spread_deg"], s["model"]["r_mm"]
        if not (0 < step < 180 and 0 <= spread <= 180 and 30 <= radius <= 1500):
            raise ValueError("Некорректная геометрия")
        places.append(s["place"])
        steps.append(step)
        radii.append(radius)
        margins.append(18-step-spread)
    # Independent medians of spacings need not sum to 360°. Report closure
    # explicitly and normalize only for the union, never for the seam margin.
    circle = sum(steps)
    centers = [360*sum(steps[:i])/circle for i in range(24)]
    ratios = [(rpm*math.pi/30)**2*r/1000/G for r in radii]
    coverage = {e: coverage_deg(centers, [min(18, band_deg(k, e)) for k in ratios])/3.6
                for e in (.05, .1)}
    j = margins.index(min(margins))
    return dict(places=places, radii=radii, minima=[abs(k-1) for k in ratios],
                closure=circle-360, coverage=coverage, steps=steps, margins=margins,
                seam=(places[j], places[(j+1)%24]), reserve_ms=margins[j]*1000/(6*rpm))


def main():
    parser = argparse.ArgumentParser(description="Расчёт по профилю без запуска установки")
    parser.add_argument("profile", type=Path)
    parser.add_argument("--rpm", type=float, required=True, help="Модуль скорости в об/мин")
    args = parser.parse_args()
    try:
        result = estimate(json.loads(args.profile.read_text(encoding="utf8")), args.rpm)
    except (OSError, KeyError, TypeError, ValueError) as err:
        parser.error(str(err))
    print("Модель равномерного вращения. Шаг и запас указаны до следующего места.")
    print("Место    r, мм    минимум, g    шаг, °    запас с разбросом, °")
    for i, r, f, step, margin in zip(*(result[k] for k in ("places","radii","minima","steps","margins"))):
        print(f"{i:5} {r:9.2f} {f:13.4f} {step:9.3f} {margin:22.3f}")
    a, b = result["seam"]
    print(f"Минимальный расчётный запас {a} → {b}  {result['reserve_ms']:.3f} мс без ошибок трекера")
    print(f"Сумма шагов минус 360°  {result['closure']:+.3f}°. Для долей шаги приведены к 360°.")
    for e, percent in result["coverage"].items():
        print(f"Хотя бы один датчик в окне при |f| ≤ {e:g} g  {percent:.2f}% оборота")


if __name__ == "__main__":
    main()
