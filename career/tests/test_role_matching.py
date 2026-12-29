"""Mixed cohort, availability and unsupported projects at the real entry points."""
import pytest

from career_ops.matching import assess, verify_requirement_offsets
from test_matching import make_candidate, job


@pytest.fixture
def profile(tmp_path):
    return make_candidate(tmp_path)


@pytest.mark.parametrize("clause,status", [
    ("2027届及以后毕业", "direct"), ("28 届及之后毕业", "direct"), ("2027届以后", "direct"),
    ("2028届以后", "not_met"), ("2029 届及以后毕业", "not_met"),
    ("2027 届和 2029 届", "not_met"), ("27届或29届", "not_met"), ("2027/2029届", "not_met"),
    ("27 届、28 届、29 届", "direct"), ("27-29届", "direct"), ("27 至 29 届", "direct"),
    ("2028 届，2029 届在读", "direct"), ("2028届和2029届", "direct"),
    ("2027届（2027年6月毕业）为主，2028届亦可", "direct"),
    ("面向 2028 年毕业的在校学生", "direct"),
    ("2027 or 2028 graduates", "direct"),
])
def test_cohort_is_a_single_condition_with_exact_offsets(profile, clause, status):
    res = assess(job("任职要求\n"+clause), profile)
    verify_requirement_offsets(res, "任职要求\n"+clause)
    parts = [c for r in res["R"] if r["priority"] == "required" for c in r["components"]
             if c["category"] == "graduation_year"]
    assert len(parts) == 1 and parts[0]["status"] == status
    assert bool(res["hard_conflicts"]) == (status == "not_met")


@pytest.mark.parametrize("title,conflict", [
    ("实习生（2028 届、2029 届）", False), ("AI 应用（27届优先）", False),
    ("27届及以后实习生", False), ("软件开发 27/29届", True), ("只招 27 届实习", True),
    ("硬件实习生（2028 或 2029 届）", False), ("AI 产品（27 届或 28 届）", False),
])
def test_title_not_independent_rejections(profile, title, conflict):
    r = assess(job("了解MCP", role_title=title), profile)
    assert bool(r["hard_conflicts"]) == conflict
    verify_requirement_offsets(r, "了解MCP")


@pytest.mark.parametrize("quote,expected", [
    ("每周到岗4-5天", "direct"), ("周出勤 4–5 天", "direct"), ("5天/周", "unknown"),
    ("每周可到岗5天", "unknown"), ("每周至少四天", "direct"), ("每周可实习三至五天", "direct"),
    ("每周需到岗4天以上", "direct"), ("每周超过4天", "unknown"),
    ("每周出勤≥5天", "unknown"), ("每周3天，五天优先", "direct"),
    ("一周在岗 5 天", "unknown"), ("一周不少于四天", "direct"),
])
def test_scheduled_attendance_has_no_start_date(profile, quote, expected):
    r = assess(job(quote), profile)
    checks = [e for e in r["E"] if e["category"]=="weekly_availability"]
    assert len(checks) == 1 and checks[0]["status"] == expected
    assert not [e for e in r["E"] if e["category"] == "start_date"]


@pytest.mark.parametrize("quote", ["到岗时间越早越好", "每周能到岗4天，需尽快到岗", "12月25日到岗"])
def test_start_date_stays_unconfirmed(profile, quote):
    assert any(e["category"]=="start_date" for e in assess(job(quote),profile)["E"])


def test_science_related_and_unrestricted_majors_not_closed(profile):
    for line in ["计算机、软件工程或相关理工科专业在读", "计算机或理工科专业", "计算机等理工类专业"]:
        r = assess(job(line), profile)
        assert not r["hard_conflicts"]
        assert any(e["category"]=="major" and e["status"] in ("partial","unknown") for e in r["E"])
    assert any(e["category"]=="major" for e in assess(job("仅限计算机专业"),profile)["hard_conflicts"])


def test_neither_grade_numbers_nor_experience_duration_are_cohorts(profile):
    r=assess(job("2026年12月实习，3个月以上，30元/天，25岁以下，工作日 9-18 点"), profile)
    assert not [e for e in r["E"] if e["category"] in ("graduation_year","weekly_availability")]
