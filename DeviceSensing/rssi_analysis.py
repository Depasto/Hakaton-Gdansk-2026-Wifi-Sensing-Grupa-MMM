"""Small, explainable RSSI features; proximity is relative, never metres."""
import math
from statistics import median, pstdev


def analyse(samples, trigger, settings, offset=0):
    values, bins, times = [], {}, []
    for at, observation in samples:
        if observation.rssi is None or observation.channel is None:
            continue
        value = observation.rssi + offset
        values.append(value)
        times.append(at)
        bins.setdefault(math.floor((at - trigger) / settings.bin_seconds), []).append(value)
    trace = {key: median(data) for key, data in bins.items()}
    result = {"samples": len(values), "bins": len(trace), "median": None, "min": None,
              "max": None, "stddev": None, "change_db": None, "proximity": "unknown",
              "eligible": False, "reason": "za mało próbek RSSI/kanału", "trace": trace}
    if not values:
        return result
    center = median(values)
    result.update(median=center, min=min(values), max=max(values), stddev=round(pstdev(values), 2),
                  change_db=max(trace.values()) - min(trace.values()),
                  proximity="close" if center >= -55 else "near" if center >= -70 else "weak")
    if (len(values) < settings.min_samples or len(trace) < settings.min_bins or
            max(times) - min(times) < settings.min_span_seconds or
            not min(times) < trigger < max(times)):
        return result
    if max(trace.values()) < settings.min_peak_rssi:
        result["reason"] = "sygnał zbyt słaby"
    elif result["change_db"] < settings.min_change_db:
        result["reason"] = "stabilny sygnał: prawdopodobne tło"
    else:
        result.update(eligible=True, reason="zmienny sygnał w oknie przejścia")
    return result


def correlation(left, right):
    common = sorted(left.keys() & right.keys())
    if len(common) < 3:
        return None
    a, b = [left[key] for key in common], [right[key] for key in common]
    mean_a, mean_b = sum(a) / len(a), sum(b) / len(b)
    covariance = sum((x - mean_a) * (y - mean_b) for x, y in zip(a, b))
    denominator = math.sqrt(sum((x - mean_a) ** 2 for x in a) * sum((y - mean_b) ** 2 for y in b))
    return None if denominator == 0 else max(-1.0, min(1.0, covariance / denominator))
