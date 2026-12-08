from math import exp, isfinite

from .labels import canonical_labels
from .seats import active, bounded, capacity, effective_minute, find_screening


def affinity(genre_list, history, minute, horizon):
    """Preference score from raw genre label lists (normalized for comparison)."""
    return affinity_for_keys(canonical_labels(genre_list), history, minute, horizon)


def affinity_for_keys(gears, history, minute, horizon):
    recent = [item for item in history if 0 <= minute - item["minute"] <= horizon]
    if not recent or not gears:
        return 0.0
    # Equivalent spellings (full-width/half-width, case) share one key so the
    # preference signal is identical for records that differ only in labels.
    best = 0.0
    for item in recent:
        item_gears = canonical_labels(item.get("genres"))
        if not item_gears:
            continue
        overlap = len(gears & item_gears)
        if overlap == 0:
            continue
        # A recent single strongly overlapping film earns higher affinity than a
        # distant viewing. Additional viewings do not drown out the waitlist clock.
        jaccard = overlap / len(gears | item_gears)
        strength = exp(-(minute - item["minute"]) / horizon) * jaccard
        if strength > best:
            best = strength
    return best


def effective_weights(policy):
    wait, affinity = policy.get("wait_weight"), policy.get("affinity_weight")
    if any(type(value) not in (int, float) or not isfinite(value) or value < 0 for value in (wait, affinity)):
        raise ValueError("候补和偏好权重须非负")
    if not 0.99 <= wait + affinity <= 1.01 or wait <= 0:
        raise ValueError("候补权重须为正，分配权重总和须为 1")
    horizon = policy.get("cooloff")
    if type(horizon) is not int or not 1 <= horizon <= 10080:
        raise ValueError("回看窗口须为 1–10080 分钟")
    return wait, affinity, horizon


def _valid(queue, screening, occupied, minute, seats, accessible):
    if queue["size"] > seats or queue["access"] > accessible:
        return False
    if queue["joined"] > minute or not queue["from"] <= screening["start"] <= queue["until"]:
        return False
    if any(row["film"] == screening["film"] and row["minute"] <= minute for row in queue["history"]):
        return False
    return (queue["member"], screening["film"]) not in occupied


def evaluate(query, records, policy, context):
    minute = effective_minute(query, context)
    screening = find_screening(records, bounded(query.get("screening"), "放映编号"))
    hold_list = [row for row in records if active(row, minute)]
    total, accessible = capacity(screening, hold_list)
    wait_weight, affinity_weight, horizon = effective_weights(policy)
    if minute >= screening["start"]:
        return {"items": [], "available": 0, "accessible_available": 0, "reason": "screening_started"}
    occupied = {(row["member"], row["film"]) for row in hold_list}
    screening_gears = canonical_labels(screening.get("genres"))
    candidates = []
    for row in records:
        if row.get("kind") != "waiting" or not _valid(row, screening, occupied, minute, total, accessible):
            continue
        wait = minute - row["joined"]
        preference = affinity_for_keys(screening_gears, row["history"], minute, horizon)
        rating = wait_weight * min(wait / 120, 1) + affinity_weight * preference
        # Ordering is total and deterministic: score desc, earlier join first,
        # then record id. Label equivalence is folded into the score above, so
        # spelling variants can no longer perturb the order.
        candidates.append(((-rating, row["joined"], row["id"]), {
            "id": row["id"], "waited_minute": wait, "seats": row["size"],
            "accessible_seats": row["access"], "score": round(rating, 4),
        }))
    ordered = sorted(candidates)
    items = []
    for rank, (_, payload) in enumerate(ordered, start=1):
        payload["rank"] = rank
        items.append(payload)
    return {"items": items, "available": total,
            "accessible_available": accessible, "reason": None}
