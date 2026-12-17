from bisect import bisect_right
from fractions import Fraction

import numpy as np


def keyframes(options, name):
    return next((row["keyframes"] for row in options.get("animations", []) if row["property"] == name), [])


def expression(options, name, default, time):
    keys = keyframes(options, name)
    if not keys:
        return str(default)
    expr = str(keys[-1]["value"])
    for left, right in reversed(list(zip(keys, keys[1:]))):
        begin, end = left["offset_ms"], right["offset_ms"]
        a, b = left["value"], right["value"]
        u = f"clip((({time})-{begin})/{end-begin},0,1)"
        mode = left.get("interpolation", "linear")
        if mode == "step":
            value = str(a)
        else:
            eased = {"linear": u, "ease_in": f"pow({u},2)", "ease_out": f"(1-pow(1-({u}),2))",
                     "ease_in_out": f"(pow({u},2)*(3-2*({u})))"}[mode]
            value = f"{a}+({b-a})*({eased})"
        expr = f"if(lt(({time}),{end}),{value},{expr})"
    return expr


def values(options, name, default, time):
    keys = keyframes(options, name)
    if not keys:
        return default
    result = np.full(time.shape, keys[-1]["value"], dtype=np.float64)
    for left, right in zip(keys, keys[1:]):
        mask = (time >= left["offset_ms"]) & (time < right["offset_ms"])
        u = (time[mask] - left["offset_ms"]) / (right["offset_ms"] - left["offset_ms"])
        mode = left.get("interpolation", "linear")
        if mode == "step":
            u.fill(0)
        elif mode == "ease_in":
            u **= 2
        elif mode == "ease_out":
            u = 1 - (1 - u)**2
        elif mode == "ease_in_out":
            u = u * u * (3 - 2 * u)
        result[mask] = left["value"] + (right["value"] - left["value"]) * u
    for index, (left, right) in enumerate(zip(keys, keys[1:])):
        if left.get("interpolation") == "step":
            end = right["offset_ms"]
            duration = min(5, (end - left["offset_ms"]) / 2)
            if index + 2 < len(keys):
                duration = min(duration, (keys[index + 2]["offset_ms"] - end) / 2)
            mask = (time >= end) & (time < end + duration)
            position = (time[mask] - end) / duration
            result[mask] = left["value"] + (result[mask] - left["value"]) * position
    return result


def ease(u, mode):
    if mode == "step":
        return int(u >= 1)
    if mode == "ease_in":
        return u*u
    if mode == "ease_out":
        return u*(2-u)
    if mode == "ease_in_out":
        return u*u*(3-2*u)
    return u


def value_at(keys, default, time, *, from_left=False):
    """Sample a visual curve on the rational output clock."""
    if not keys:
        return default
    index = bisect_right(keys, time, key=lambda row: row["offset_ms"]) - 1
    if from_left and index > 0 and keys[index]["offset_ms"] == time:
        index -= 1
    index = max(0, index)
    left = keys[index]
    a = Fraction(str(left["value"]))
    if index == len(keys) - 1 or time <= left["offset_ms"]:
        return a
    right = keys[index + 1]
    b = Fraction(str(right["value"]))
    mode = left.get("interpolation", "linear")
    if mode == "step":
        return a
    u = Fraction(time - left["offset_ms"], right["offset_ms"] - left["offset_ms"])
    return a + (b-a)*ease(u, mode)


def rect_in_bounds(options, prefix, rect):
    """Check each piece of x+w and y+h, including interior cubic extrema."""
    for position, size in (("x", "w"), ("y", "h")):
        curves = [keyframes(options, f"{prefix}.{key}") for key in (position, size)]
        defaults = [Fraction(str(rect[key])) for key in (position, size)]
        times = sorted({row["offset_ms"] for keys in curves for row in keys})

        def total(time, from_left=False):
            return sum(value_at(keys, base, time, from_left=from_left) for keys, base in zip(curves, defaults))

        if any(total(t) > 1 for t in times):
            return False
        for start, end in zip(times, times[1:]):
            length = end - start
            a = total(start)
            b = total(start + Fraction(length, 3)) - a
            c = total(start + Fraction(2*length, 3)) - a
            d = total(end, from_left=True) - a
            # Interpolate in u=0..1, then find the roots of the derivative.
            cubic = Fraction(9, 2)*(3*b - 3*c + d)
            quadratic = Fraction(9, 2)*(4*c - 5*b - d)
            linear = d - cubic - quadratic
            roots = np.polynomial.polynomial.polyroots([float(linear), float(2*quadratic), float(3*cubic)])
            if a + d > 1 or any(abs(u.imag) < 1e-12 and 0 < u.real < 1 and
                                np.polynomial.polynomial.polyval(u.real, [a, linear, quadratic, cubic]) > 1+1e-12
                                for u in roots):
                return False
    return True
