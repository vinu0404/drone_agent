"""Turn a text frame description into structured objects.

"Blue Ford F150 pickup truck at main gate"     -> vehicle, label "pickup truck", color blue, make Ford, model F150
"Two people in dark jackets loitering near fence" -> 2 x person, clothing "dark jackets", activity loitering

Deterministic and vocabulary-based on purpose: text scenarios are the test fixture for the
rules, so their parsing must be exact and repeatable. Real video goes through the VLM,
which fills the same fields.
"""

import re

from pipeline.models import ObjectObservation

COLORS = {
    "black", "white", "grey", "gray", "silver", "red", "blue", "green", "yellow", "orange",
    "brown", "beige", "maroon", "navy", "dark", "purple", "gold",
}
MAKES = {
    "ford", "toyota", "honda", "tata", "mahindra", "maruti", "suzuki", "hyundai", "kia", "bmw",
    "mercedes", "audi", "chevrolet", "nissan", "tesla", "volkswagen", "jeep", "dodge", "ram",
    "volvo", "isuzu", "ashok", "eicher",
}
# noun (possibly two words) -> (class, normalized label). Longer phrases are matched first.
NOUNS: dict[str, tuple[str, str]] = {
    "pickup truck": ("vehicle", "pickup truck"),
    "delivery van": ("vehicle", "van"),
    "box truck": ("vehicle", "truck"),
    "pickup": ("vehicle", "pickup truck"),
    "truck": ("vehicle", "truck"),
    "lorry": ("vehicle", "truck"),
    "car": ("vehicle", "car"),
    "sedan": ("vehicle", "car"),
    "hatchback": ("vehicle", "car"),
    "suv": ("vehicle", "suv"),
    "van": ("vehicle", "van"),
    "bus": ("vehicle", "bus"),
    "motorcycle": ("vehicle", "motorcycle"),
    "motorbike": ("vehicle", "motorcycle"),
    "scooter": ("vehicle", "motorcycle"),
    "bicycle": ("vehicle", "bicycle"),
    "vehicle": ("vehicle", "vehicle"),
    "person": ("person", "person"),
    "man": ("person", "person"),
    "woman": ("person", "person"),
    "men": ("person", "person"),
    "women": ("person", "person"),
    "people": ("person", "person"),
    "persons": ("person", "person"),
    "individual": ("person", "person"),
    "intruder": ("person", "person"),
    "intruders": ("person", "person"),
    "worker": ("person", "person"),
    "workers": ("person", "person"),
    "guard": ("person", "person"),
    "visitor": ("person", "person"),
    "pedestrian": ("person", "person"),
    "child": ("person", "person"),
    "dog": ("animal", "dog"),
    "cow": ("animal", "cow"),
    "cat": ("animal", "cat"),
}
NON_OBJECT_PHRASES = {"car park", "truck stop", "bus stop", "man made"}
# Known models whose body type is not obvious from the name.
MODEL_TYPES = {"F150": "pickup truck", "F250": "pickup truck", "HILUX": "pickup truck", "RAM": "pickup truck",
               "SILVERADO": "pickup truck", "TACOMA": "pickup truck", "BOLERO": "suv", "SCORPIO": "suv",
               "THAR": "suv", "INNOVA": "van", "ACE": "truck"}
KNOWN_MODELS = {m.lower() for m in MODEL_TYPES} | {
    "camry", "corolla", "fortuner", "civic", "city", "swift", "creta", "nexon", "verna", "accord", "mustang",
    "transit", "ranger", "explorer", "prius", "altroz", "dzire", "ertiga", "carry", "bolero",
}


def _is_model(token: str) -> bool:
    return bool(_MODEL_RE.match(token)) or token in KNOWN_MODELS


def _model_name(token: str) -> str:
    """'f-150' -> 'F150', 'hilux' -> 'Hilux'."""
    return token.upper().replace("-", "") if any(c.isdigit() for c in token) else token.capitalize()


PLURAL_NOUNS = {"men", "women", "people", "persons", "intruders", "workers"}
NUMBERS = {"one": 1, "a": 1, "an": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "several": 3, "couple": 2}
ACTIVITIES = {
    "loitering": "loitering", "lingering": "loitering", "standing": "standing", "waiting": "standing",
    "walking": "walking", "running": "running", "climbing": "climbing", "crouching": "crouching",
    "hiding": "hiding", "parked": "parked", "parking": "parking", "entering": "entering",
    "leaving": "leaving", "exiting": "leaving", "driving": "driving", "idling": "idling",
    "carrying": "carrying", "looking": "looking around", "arriving": "arriving", "unloading": "unloading",
}
EMPTY_MARKERS = ("no activity", "nothing", "empty", "all clear", "no one", "nobody", "no vehicles", "no people")

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)?")
_MODEL_RE = re.compile(r"^[a-z]*\d+[a-z0-9-]*$")  # f150, f-150, x5, 3008


def _tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _find_nouns(tokens: list[str]) -> list[tuple[int, int, str]]:
    """(start, end_exclusive, noun_key) for each object noun, longest match first, no overlaps."""
    found: list[tuple[int, int, str]] = []
    i = 0
    while i < len(tokens):
        two = " ".join(tokens[i : i + 2])
        if two in NON_OBJECT_PHRASES:
            i += 2
            continue
        if two in NOUNS:
            found.append((i, i + 2, two))
            i += 2
            continue
        if tokens[i] in NOUNS:
            # "a man made object" etc. are rare in scenarios; "man" is always a person here.
            found.append((i, i + 1, tokens[i]))
        i += 1
    return found


def parse_description(text: str) -> list[ObjectObservation]:
    lowered = text.lower()
    if any(marker in lowered for marker in EMPTY_MARKERS) and not _find_nouns(_tokens(lowered)):
        return []
    tokens = _tokens(lowered)
    nouns = _find_nouns(tokens)
    objects: list[ObjectObservation] = []
    prev_end = 0
    for idx, (start, end, key) in enumerate(nouns):
        obj_class, label = NOUNS[key]
        if "no" in tokens[max(prev_end, start - 2) : start]:  # "no people", "no vehicles"
            prev_end = end
            continue
        next_start = nouns[idx + 1][0] if idx + 1 < len(nouns) else len(tokens)
        before = tokens[prev_end:start]
        after = tokens[end:next_start]
        attrs: dict = {}

        near = before[-4:]  # attributes must sit right before the noun ("blue Ford F150 truck")
        colors = [t for t in near if t in COLORS]
        if colors and obj_class == "vehicle":
            attrs["color"] = colors[-1] if colors[-1] != "gray" else "grey"
        makes = [t for t in near if t in MAKES]
        if makes and obj_class == "vehicle":
            make = makes[-1]
            attrs["make"] = make.capitalize() if make not in {"bmw"} else make.upper()
            mi = near.index(make)
            if mi + 1 < len(near) and _is_model(near[mi + 1]):
                attrs["model"] = _model_name(near[mi + 1])
        if obj_class == "person":
            clothing = _clothing(after) or _clothing(before)
            if clothing:
                attrs["clothing"] = clothing
            carried = _after_word(after, "carrying")
            if carried:
                attrs["carrying"] = carried
        for t in (*before[-3:], *after):
            if t in ACTIVITIES:
                attrs["activity"] = ACTIVITIES[t]
                break

        count = 1
        for t in before[-3:]:
            if t in NUMBERS:
                count = NUMBERS[t]
            elif t.isdigit():
                count = int(t)
        if key in PLURAL_NOUNS and count == 1 and not any(t in NUMBERS or t.isdigit() for t in before[-3:]):
            count = 2  # "people" with no number: at least two
        for _ in range(min(count, 20)):
            objects.append(ObjectObservation(object_class=obj_class, label=label, attributes=dict(attrs)))
        prev_end = end
    objects.extend(_vehicles_named_by_make_only(tokens, nouns))
    return objects


def _vehicles_named_by_make_only(tokens: list[str], nouns: list[tuple[int, int, str]]) -> list[ObjectObservation]:
    """'Blue Ford F150 spotted at garage' has no vehicle noun; the make implies a vehicle."""
    found = []
    for i, t in enumerate(tokens):
        if t not in MAKES:
            continue
        # Skip makes that belong to a following vehicle noun in the same phrase.
        nxt = next((n for n in nouns if n[0] > i), None)
        if nxt and NOUNS[nxt[2]][0] == "vehicle" and nxt[0] - i <= 4:
            continue  # the same 4-token window the main loop uses
        attrs: dict = {"make": t.upper() if t == "bmw" else t.capitalize()}
        if i + 1 < len(tokens) and _is_model(tokens[i + 1]):
            attrs["model"] = _model_name(tokens[i + 1])
        prev = tokens[max(0, i - 2) : i]
        colors = [c for c in prev if c in COLORS]
        if colors:
            attrs["color"] = colors[-1] if colors[-1] != "gray" else "grey"
        for w in tokens[i + 1 :]:
            if w in ACTIVITIES:
                attrs["activity"] = ACTIVITIES[w]
                break
        label = MODEL_TYPES.get(attrs.get("model", "").upper(), "vehicle")
        found.append(ObjectObservation(object_class="vehicle", label=label, attributes=attrs))
    return found


def _clothing(tokens: list[str]) -> str | None:
    """Words after 'in'/'wearing' up to and including the garment, e.g. 'in a black hoodie'."""
    for marker in ("wearing", "in"):
        if marker not in tokens:
            continue
        words: list[str] = []
        for t in tokens[tokens.index(marker) + 1 : tokens.index(marker) + 6]:
            if t in {"a", "an", "the"}:
                continue
            if t in _GARMENTS:
                words.append(t)
                return " ".join(words)
            if t in COLORS or t in _CLOTHING_WORDS:
                words.append(t)
                continue
            break
        if words and any(w in COLORS for w in words) and len(words) <= 2:
            return " ".join(words)  # "in black" with no garment word
    return None


_CLOTHING_WORDS = {"hi-vis", "high-vis", "reflective", "striped", "long", "short", "hooded", "safety", "work"}
_GARMENTS = {"hoodie", "hoodies", "jacket", "jackets", "shirt", "shirts", "tshirt", "t-shirt", "coat", "coats",
             "uniform", "uniforms", "vest", "vests", "cap", "caps", "hat", "hats", "helmet", "helmets", "hood",
             "sweater", "kurta", "saree", "jeans", "clothes", "clothing", "overalls", "raincoat"}


def _after_word(tokens: list[str], word: str) -> str | None:
    if word not in tokens:
        return None
    i = tokens.index(word) + 1
    words = [t for t in tokens[i : i + 3] if t not in {"a", "an", "the"}]
    return " ".join(words[:2]) or None
