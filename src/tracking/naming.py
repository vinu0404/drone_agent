"""How objects are named in logs and alerts.

Alerts use a short subject ("Person", "Blue Ford F150"); logs add clothing for people
("Person in black hoodie"). Formats follow the spec examples:
    log:   "Blue Ford F150 spotted at garage, 12:00."
    alert: "Person loitering at main gate, 00:01."
"""

from typing import Any


def subject(object_class: str, label: str, attributes: dict[str, Any], detailed: bool = False) -> str:
    if object_class == "person":
        if detailed and attributes.get("clothing"):
            return f"Person in {attributes['clothing']}"
        return "Person"
    parts: list[str] = []
    if attributes.get("color"):
        parts.append(str(attributes["color"]))
    if attributes.get("make"):
        parts.append(str(attributes["make"]))
        if attributes.get("model"):
            parts.append(str(attributes["model"]))
        elif label not in {"vehicle"}:
            parts.append(label)
    else:
        parts.append(label)
    text = " ".join(parts)
    return text[:1].upper() + text[1:]


def count_word(n: int) -> str:
    return {1: "once", 2: "twice", 3: "three times"}.get(n, f"{n} times")


def entity_signature(object_class: str, label: str, attributes: dict[str, Any]) -> str | None:
    """Attribute signature used to re-identify a person/vehicle across visits in text mode.

    Returns None when there is nothing distinctive (a plain "car" or "person"), so that
    unrelated plain objects are never merged into one identity.
    """
    if object_class == "vehicle":
        color, make, model = attributes.get("color"), attributes.get("make"), attributes.get("model")
        if not (color or make):
            return None
        kind = label if not make else (model or label)
        return "|".join(["vehicle", str(color or "?"), str(make or "?"), str(kind).lower()])
    if object_class == "person":
        clothing = attributes.get("clothing")
        return f"person|{clothing}" if clothing else None
    return None
