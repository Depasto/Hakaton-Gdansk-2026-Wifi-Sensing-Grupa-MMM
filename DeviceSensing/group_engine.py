"""Conservative grouping for one controlled passage, not identity inference."""
from dataclasses import dataclass
from itertools import combinations

from .rssi_analysis import analyse, correlation


@dataclass(frozen=True)
class GroupResult:
    macs: tuple[str, ...]
    confidence: str
    reason: str
    candidates: tuple[dict, ...] = ()


def propose_group(window, trigger, settings):
    features = {mac: analyse(samples, trigger, settings, settings.rssi_offsets.get(mac, 0))
                for mac, samples in sorted(window.items()) if samples}
    candidates = tuple({"mac": mac, **{key: value for key, value in data.items() if key != "trace"}}
                       for mac, data in features.items())
    eligible = [mac for mac, data in features.items() if data["eligible"]]
    def uncertain(reason):
        return GroupResult((), "insufficient", reason, candidates)
    if not eligible:
        return uncertain("Brak urządzeń z wystarczającym, zmiennym sygnałem. To nie dowód nieobecności.")
    if len(eligible) > 3:
        return uncertain("Więcej niż 3 kandydatów; nie wybieram arbitralnie trzech.")
    correlations = []
    for left, right in combinations(eligible, 2):
        a, b = features[left], features[right]
        if abs(a["median"] - b["median"]) > settings.max_median_gap_db:
            return uncertain("Zbyt duża różnica względnej siły sygnału kandydatów.")
        coefficient = correlation(a["trace"], b["trace"])
        if coefficient is None or coefficient < settings.min_correlation:
            return uncertain("Przebiegi RSSI nie są zgodne lub brakuje wspólnych przedziałów czasu.")
        correlations.append(coefficient)
    confidence = "high" if correlations and min(correlations) >= 0.8 else "moderate"
    return GroupResult(tuple(eligible), confidence,
                       "Kandydaci zgodni czasowo i sygnałowo; wiarygodność jest oceną heurystyczną.", candidates)
