"""Compare MAC sets without changing stored reference groups."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Comparison:
    status: str
    group_id: str | None
    reason: str


def compare_group(result, groups):
    current = set(result.macs)
    if not current:
        return Comparison("INCONCLUSIVE", None, result.reason)
    for group in groups:
        if current == set(group["macs"]):
            return Comparison("OK", group["id"], "Zestaw MAC zgodny z zapisanym wzorcem.")
    supersets = [g for g in groups if current < set(g["macs"])]
    if len(supersets) == 1:
        return Comparison("WARNING", supersets[0]["id"],
                          "Zaobserwowano część wzorca; brak próbek nie oznacza braku urządzenia.")
    if len(supersets) > 1:
        return Comparison("INCONCLUSIVE", None, "Niepełny zestaw pasuje do kilku wzorców.")
    overlap = [(len(current & set(g["macs"])) / len(current | set(g["macs"])), g) for g in groups]
    best = max((score for score, _ in overlap), default=0)
    matches = [g for score, g in overlap if score == best and score > 0]
    if len(matches) == 1:
        return Comparison("ALERT", matches[0]["id"], "Zestaw częściowo pasuje do wzorca, ale zawiera inne MAC.")
    if matches:
        return Comparison("INCONCLUSIVE", None, "Kilka wzorców pasuje równie dobrze.")
    return Comparison("NEW_GROUP", None, "Nowy zestaw MAC; zapis wymaga zatwierdzenia.")
