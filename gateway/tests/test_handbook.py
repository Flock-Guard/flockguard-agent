"""Values and rules taken from the Aviagen handbook 2025 ([H]) and the
Performance Objectives 2022 ([P]).  Pages are in reference.py."""
import pytest

from flockguard import reference as ref
from flockguard.safety import Context, classify


def reading(**kw):
    return {"temp": 22.0, "rh": 60.0, "co2": 1500, "nh3": 8, "ok": True, **kw}


# ---------------- humidity by age ([H] p. 29, p. 33, Table 6.1) ----------------
@pytest.mark.parametrize("age,rh,temp,problem", [
    (1, 55, 30, "dry"),      # first 3 days: 60-70 %
    (1, 65, 30, None),
    (1, 75, 30, "humid"),
    (5, 45, 27, "dry"),      # until day 10: above 50 %
    (5, 75, 27, None),       # before day 7 high RH is not a wet-litter problem yet
    (8, 75, 23, "humid"),    # from day 7: above 70 % wets the litter
    (8, 48, 23, "dry"),
    (12, 48, 22, None),      # after brooding, dry air only matters above 29 °C
    (21, 48, 30, "hot_dry"),
    (21, 72, 22, "humid"),
    (21, 60, 22, None),
])
def test_rh_by_age(age, rh, temp, problem):
    target = temp                          # keep temperature itself normal
    level, problems = ref.classify_state(reading(rh=rh, temp=temp), age, target)
    if problem is None:
        assert level == "normal" and problems == []
    else:
        assert level == "air" and len(problems) == 1
        word = {"dry": "below", "humid": "above", "hot_dry": "below"}[problem]
        assert word in problems[0] and f"{rh}%" in problems[0]
        ar_problem = ref.classify_state(reading(rh=rh, temp=temp), age, target, lang="ar")[1][0]
        assert "الرطوبة" in ar_problem


def test_rh_does_not_hide_a_worse_level():
    level, problems = ref.classify_state(reading(temp=30, rh=80), 21, 22)
    assert level == "critical" and len(problems) == 2       # +8 °C stays critical, RH is added


def test_missing_rh_is_not_a_problem():
    r = reading(); r.pop("rh")
    assert ref.classify_state(r, 1, 22) == ("normal", [])


# ---------------- heater ([H] p. 65, p. 77) ----------------
def ctx(temp):
    return Context(reading=reading(temp=temp), devices={"fan": 30, "heater": 0, "curtain": 20},
                   age_days=21, target_temp=22.0)


@pytest.mark.parametrize("temp,cat", [(21.0, "A"), (22.0, "A"), (22.1, "REJECT"), (23.0, "REJECT")])
def test_heater_switches_off_at_the_set_point(temp, cat):
    assert classify({"device": "heater", "value": 1}, ctx(temp)).category == cat


def test_heater_off_is_always_allowed():
    assert classify({"device": "heater", "value": 0}, ctx(30)).category == "A"


# ---------------- checklists for goals 2 and 3 ----------------
def test_guidance_has_the_checklists_with_pages():
    g = ref.guidance(0)
    for key in ("new_flock_checklist", "water_drop_checks"):
        assert len(g[key]) >= 5
        assert all("p. " in line for line in g[key]), key
    text = " ".join(g["new_flock_checklist"])
    assert "24 h" in text and "30 °C" in text and "60-70 %" in text and "18-21 °C" in text
    assert "Table 2.2" in " ".join(g["water_drop_checks"])
    assert g["rh_acceptable_pct_for_age"] == [60.0, 70.0]
    assert ref.guidance(21)["rh_acceptable_pct_for_age"] == [None, 70.0]


def test_agent_is_told_to_use_the_checklists():
    from flockguard.agent import SYSTEM_PROMPT
    assert "new_flock_checklist" in SYSTEM_PROMPT and "water_drop_checks" in SYSTEM_PROMPT


# ---------------- [P] values (checked against the PDF on 11 Dec 2026) ----------------
def test_performance_objectives_spot_values():
    # As-hatched table, p. 4: day 0, 7, 21, 35, 56 (body weight g, daily intake g)
    assert [ref.BODY_WEIGHT_G[d] for d in (0, 7, 21, 35, 56)] == [44, 211, 1010, 2295, 4297]
    assert [ref.DAILY_FEED_G[d] for d in (1, 7, 21, 35, 56)] == [13, 35, 106, 183, 236]
    assert "p. 4" in ref.__doc__ and "p. 3:" not in ref.__doc__
