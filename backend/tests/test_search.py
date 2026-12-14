import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from onroad.search_match import search  # noqa: E402


def car(brand, name, body, fuels="Petrol", rank=None):
    return {"brand": brand, "brand_slug": brand.lower().replace(" ", "_"), "name": name, "body_type": body, "fuels": fuels, "from_inr": 1, "sales_rank": rank}


ROWS = [car("Hyundai", "Creta", "SUV", "Petrol,Diesel", 1), car("Hyundai", "i20", "Hatchback"), car("Maruti Suzuki", "Swift", "Hatchback", "Petrol,CNG"),
        car("Honda 2Wheelers", "Activa", "Scooter"), car("Ather Energy", "450X", "Electric Scooter", "Electric"), car("Royal Enfield", "Classic 350", "Cruiser"),
        car("Royal Enfield", "Classic 650", "Cruiser"), car("Mahindra", "XUV 7XO", "SUV", "Diesel"), car("Citroën", "C3", "Hatchback"), car("Hero MotoCorp", "Splendor+", "Commuter")]


def names(q): return [r["name"] for r in search(q, ROWS)]


def test_case_spacing_and_order():
    for q in ("creta", "CRETA", "CrEtA", " Hyundai  creta", "creta hyundai", "CRETA price in 2026"): assert names(q) == ["Creta"], q
    assert names("I 20") == names("i-20") == names("I20") == ["i20"]
    assert names("citroen") == ["C3"]
    assert names("splendor plus") == names("SPLENDOR+") == ["Splendor+"]
    assert names("Activa 6G") == ["Activa"]


def test_spelling_slips():
    for q, want in {"kreta": "Creta", "aktiva": "Activa", "splender": "Splendor+", "hundai": "Creta", "royal enfeild classic 350": "Classic 350"}.items():
        assert names(q)[:1] == [want], q
    assert "Classic 650" not in names("clasic 350")          # numbers are never guessed


def test_everyday_words():
    assert set(names("scooty")) == {"Activa", "450X"}
    assert names("Electric Scooter") == ["450X"]
    assert names("diesel suv") == ["Creta", "XUV 7XO"]
    assert names("zzzz") == []
