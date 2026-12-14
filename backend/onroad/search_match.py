"""Forgiving vehicle search: any letter case, any word order, spacing and hyphens, small spelling slips, extra words
("creta price in hyderabad") and everyday words ("scooty", "electric scooter", "diesel suv").
The Android app has the same rules in data/CarSearch.kt; change both together."""
import re
import unicodedata

FILLER = set("price prices cost rate on road onroad ex showroom in of the a an for with and new latest best top buy my india model models "
             "variant variants mileage average specs review top emi offer offers vs or near me show".split())
SCOOTER, BIKES = {"Scooter", "Electric Scooter"}, {"Adventure", "Commuter", "Cruiser", "Sports", "Street"}
NICK = {"royal_enfield": "re", "volkswagen": "vw", "mercedes": "merc benz", "harley": "hd", "land_rover": "lr range rover"}


def words(text: str) -> list[str]:
    t = unicodedata.normalize("NFD", (text or "").lower())
    return re.findall(r"[a-z0-9]+", "".join(c for c in t if not unicodedata.combining(c)).replace("+", " plus "))


def _kind(token: str, body: str, fuels: str) -> bool:
    """Does an everyday word describe this vehicle?"""
    if token in ("scooty", "scooties", "scooter", "scooters", "moped"): return body in SCOOTER
    if token in ("bike", "bikes", "motorcycle", "motorcycles", "motorbike"): return body in BIKES
    if token in ("car", "cars"): return body not in SCOOTER and body not in BIKES
    if token in ("ev", "evs", "electric"): return "electric" in fuels or body == "Electric Scooter"
    if token in ("petrol", "diesel", "cng", "hybrid"): return token in fuels
    if token in ("mpv", "muv"): return body == "MUV"
    return len(token) >= 3 and body.lower().startswith(token.rstrip("s")) and body not in SCOOTER


def slips(a: str, b: str, limit: int) -> int:
    """Edits between two words, a swapped pair counting as one; gives up past `limit`."""
    if abs(len(a) - len(b)) > limit: return limit + 1
    old, prev = [], list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            v = min(prev[j] + 1, cur[-1] + 1, prev[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y: v = min(v, old[j - 2] + 1)
            cur.append(v)
        old, prev = prev, cur
    return prev[-1]


def _strict(t: str, name: list[str], brand: list[str], flat: str, body: str, fuels: str) -> int:
    if t in name: return 100
    if any(w.startswith(t) for w in name): return 80
    if t in brand: return 60
    if any(w.startswith(t) for w in brand): return 50
    if _kind(t, body, fuels): return 40
    return 35 if len(t) >= 4 and t in flat else 0


def _loose(t: str, name: list[str], brand: list[str]) -> int:
    limit = 2 if len(t) >= 6 else 1 if len(t) >= 4 else 0
    if not limit or not t.isalpha(): return 0             # never guess at numbers: a 350 is not a 650
    best = min((slips(t, p, limit) + (0 if w in name else .5) for w in name + brand if w.isalpha() and len(w) >= 4
                for p in {w, w[:len(t)]}), default=9)
    return int(30 - 8 * best) if best <= limit + .5 else 0


def search(query: str, rows: list[dict], limit: int = 40) -> list[dict]:
    """rows need name, brand, brand_slug, body_type, fuels, from_inr and (optional) sales_rank. Best match first."""
    tokens = [t for t in words(query) if t not in FILLER and not re.fullmatch(r"20[12]\d|\dg", t)] or words(query)
    flat_q = "".join(tokens)
    if len(flat_q) < 2: return []
    cars = []
    for r in rows:
        name, brand = words(r["name"]), words(r["brand"])
        brand += next((v.split() for k, v in NICK.items() if r["brand_slug"].startswith(k)), [])
        cars.append((r, name, brand, "".join(brand + name), r.get("body_type") or "", (r.get("fuels") or "").lower()))
    table = []
    for t in tokens:
        s = [_strict(t, *c[1:]) for c in cars]
        table.append(s if any(s) else [_loose(t, c[1], c[2]) for c in cars])
    found = []
    for i, c in enumerate(cars):
        got = [col[i] for col in table]; flat_name = "".join(c[1])
        whole = 400 if flat_q in (flat_name, "".join(words(c[0]["brand"])) + flat_name) else 200 if flat_name.startswith(flat_q) else 120 if len(flat_q) >= 4 and flat_q in c[3] else 0
        if all(got) or whole: found.append((whole + sum(got), c[0]))
    if not found and len(tokens) > 2:                       # one word nobody knows should not hide the rest
        found = [(sum(col[i] for col in table), c[0]) for i, c in enumerate(cars) if sum(col[i] > 0 for col in table) == len(tokens) - 1]
    found.sort(key=lambda f: (-f[0], f[1].get("sales_rank") or 9999, f[1].get("from_inr") or 1e12))
    return [r for _, r in found[:limit]]
