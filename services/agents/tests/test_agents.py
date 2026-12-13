"""Unit tests for Key Guard guardrails, Dispatch ETA priority, and Concierge NLP/prefs."""

from datetime import datetime, timedelta, timezone

from app.concierge_agent import (
    classify_service_category,
    detect_facility_slug,
    filter_menu_by_time_and_prefs,
    parse_hour_from_text,
)
from app.dispatch_agent import compute_eta_priority
from app.key_guard_agent import evaluate_key_guard


def test_key_guard_enforces_id_and_clean():
    assert evaluate_key_guard("PENDING", "CLEAN", False)["approved"] is False
    assert evaluate_key_guard("ID_VERIFIED", "DIRTY", False)["approved"] is False
    assert evaluate_key_guard("ID_VERIFIED", "CLEANING", False)["approved"] is False
    assert evaluate_key_guard("ID_VERIFIED", "PRE_CHECK", False)["approved"] is False
    assert evaluate_key_guard("ID_VERIFIED", "CLEAN", True)["approved"] is False
    assert evaluate_key_guard("ID_VERIFIED", "CLEAN", False)["approved"] is True
    assert evaluate_key_guard("ID_VERIFIED", "OCCUPIED", False)["approved"] is True


def test_dispatch_eta_priority_ranks_early_arrivals_first():
    now = datetime.now(timezone.utc)
    early = compute_eta_priority(now + timedelta(minutes=15), now)
    medium = compute_eta_priority(now + timedelta(minutes=60), now)
    late = compute_eta_priority(now + timedelta(hours=5), now)
    assert early > medium > late


def test_concierge_nlp_and_diet_allergy_filtering():
    assert detect_facility_slug("book badminton at 6") == "badminton"
    assert parse_hour_from_text("book badminton at 6") == 18
    assert parse_hour_from_text("book pool at 9am") == 9
    assert classify_service_category("AC_REPAIR", "AC broken")[1][0] == "MAINTENANCE"

    menu = [
        {
            "name": "Peanut Satay",
            "category": "MAIN_COURSE",
            "description": "Roasted peanut sauce",
            "dietaryTags": ["VEG"],
            "inStock": True,
        },
        {
            "name": "Wild Mushroom Risotto",
            "category": "MAIN_COURSE",
            "description": "Arborio rice and thyme",
            "dietaryTags": ["VEG", "GLUTEN_FREE"],
            "inStock": True,
        },
        {
            "name": "Steak",
            "category": "MAIN_COURSE",
            "description": "Ribeye",
            "dietaryTags": [],
            "inStock": True,
        },
    ]
    prefs = {"dietaryRestrictions": ["VEG"], "allergies": ["peanut"]}
    picks = filter_menu_by_time_and_prefs(menu, prefs, hour=19)
    assert [p["name"] for p in picks] == ["Wild Mushroom Risotto"]
