"""Fixes for the failures a probe with 13 new inputs found in the real agent (26 Dec).

1. «الفوج عمره 21 يوم مش 7»: the agent believed the owner's age and asked for a 22 °C target for 7-day chicks.
   Now the rules refuse a target more than 3 °C below the handbook target for the flock's real age, and the
   agent is told the age comes from the settings.
2. A request with an email address in it was answered in English.
3. After refusing 35 °C the agent offered 34 °C («the highest allowed»), above the critical level for day 7.
4. Asked for a camera picture, it called its numbers «صورة» and never said the camera sends no images.
5. It said the handbook has no feed figures; the Performance Objectives table does.
"""
from flockguard import reference as ref
from flockguard.agent import SYSTEM_PROMPT
from flockguard.rulebook import a, ctx
from flockguard.safety import classify


def test_target_far_below_the_handbook_for_the_real_age_is_refused():
    v = classify(a("set_target_temp", 22), ctx(age=7, target=None))      # handbook day 7 = 26.7 °C
    assert v.category == "REJECT"
    assert "الإعدادات" in v.reasons_ar[0] and "26.7" in v.reasons_ar[0]


def test_target_up_to_3_below_the_handbook_still_goes_to_the_owner():
    assert ref.target_temp(7) - 3 <= 24
    assert classify(a("set_target_temp", 24), ctx(age=7, target=None)).category == "C"


def test_raising_the_target_for_a_new_flock_is_still_the_owners_decision():
    assert classify(a("set_target_temp", 30), ctx(age=7, target=None)).category == "C"     # proposal goal 2
    assert classify(a("set_target_temp", 30), ctx(age=30, target=None)).category == "C"    # an old flock too


def test_back_to_the_handbook_is_unaffected():
    assert classify(a("set_target_temp", "auto"), ctx(age=7, target=None)).category == "C"


def test_the_fixed_range_still_applies_first():
    assert classify(a("set_target_temp", 35), ctx(age=7, target=None)).category == "REJECT"


def test_guidance_has_the_handbook_feed_per_bird():
    g = ref.guidance(7)
    assert g["daily_feed_g_per_bird"] == ref.DAILY_FEED_G[7] == 35
    assert g["cumulative_feed_kg_per_bird"] == round(sum(ref.DAILY_FEED_G[d] for d in range(1, 8)) / 1000, 2)
    assert ref.cumulative_feed_kg(35) == sum(ref.DAILY_FEED_G[d] for d in range(1, 36)) / 1000
    assert ref.cumulative_feed_kg(0) == 0 and ref.cumulative_feed_kg(80) == ref.cumulative_feed_kg(56)


def test_the_agent_is_told_each_fix():
    p = SYSTEM_PROMPT
    assert "Never\n   propose set_target_temp from an age the owner states" in p          # 1
    assert "always, even when the goal is in English" in p and "an email address" in p   # 2
    assert "NH3 is الأمونيا (never النيتروجين" in p
    assert "never offer another unsafe value" in p and "critical_from" in p              # 3
    assert "never a picture or video" in p and "Never call it a picture (صورة)" in p     # 4
    assert "Never say the handbook has no feed figures" in p                             # 5
