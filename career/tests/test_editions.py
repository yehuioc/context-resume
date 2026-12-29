"""A fictional profile exercises the same editorial path as the single-job packet."""
import copy
import json
from pathlib import Path

import pytest

from career_ops import editions
from career_ops.candidate import CandidateError, load_candidate, sha256_bytes, verify_candidate_current
from career_ops.materials import MaterialError, _resume, verify_claim_audit
from career_ops.matching import assess
from test_matching import make_candidate, job


@pytest.fixture
def profile(tmp_path):
    source = tmp_path / "previous.md"
    source.write_text("# 旧版\n\n### 文库｜资料检索\n\n- 旧稿显示引用。\n", encoding="utf-8")
    path = Path(make_candidate(tmp_path)["_profile_path"])
    raw = json.loads(path.read_text("utf-8"))
    facts = {f["id"]: f for f in raw["facts"]}
    facts["PY"]["approved_variants"] = ["工具　Python"]
    facts["ROLE"]["approved_variants"] = ["协作　负责调试与验证"]
    facts["PB"]["approved_variants"] = ["读取　按权限读取原文。", "测试　核对返回原文。"]
    for fid, kind, text in [("C", "coursework", "课程  编程"), ("H", "resume_title", "文库｜资料查阅"),
                            ("M", "resume_meta", "职责  检索  |  技术栈  MCP"), ("R", "project", "核对　读回文件。")]:
        item = dict(facts["PB"], id=fid, kind=kind, text=text, resume_only=True,
                    approved_variants=[], project_name="旧的别名")
        if fid == "H":
            item.update(benchmark_project="文库", topics=["MCP"])
        raw["facts"].append(item)
    old = {"path": str(source), "sha256": sha256_bytes(source.read_bytes()), "locator": "原稿"}
    raw["materials"]["resume"] = {
        "benchmark": old, "availability": "AV", "education": ["ED", "C"], "collaboration": "ROLE:1",
        "directions": {k: {"target": title, "titles": [title], "focus": title, "terms": [title],
                           "skills": ["PY:1"], "limit": 1, "groups": [["H", "M", v, "R"]]}
                       for k, title, v in [("ai", "应用", "PB:1"), ("qa", "软件测试", "PB:2")]}}
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return load_candidate(path)


def test_same_calibrated_sentence_reaches_print_and_jd(profile):
    observation = job("工作职责\n使用 MCP 读取文件。\n任职要求\n了解 Python。")
    observation["role_title"] = "软件测试（应用）"
    result = assess(observation, profile)
    assert any("读取文件" in r["quote"] and r["priority"] == "responsibility" for r in result["requirements"])
    md, claims, blocks = _resume(profile, observation, result)
    assert md.count("### ") == 1 and "旧的别名" not in md
    assert "核对返回原文" in md and "按权限读取" not in md
    assert [b["text"] for b in blocks if b["kind"] == "bullet"] == [
        b["text"] for b in editions.compose(profile, {"requirements": []}, "qa")[2] if b["kind"] == "bullet"]
    assert "按权限读取" in editions.compose(profile, {"requirements": []}, "ai")[0]
    review = editions.comparison(profile, blocks)
    assert "旧稿显示引用" in review and "核对返回原文" in review
    claims[-1]["text"] = "从未审核的数字"
    with pytest.raises(CandidateError):
        verify_claim_audit(profile, {"candidate_hash": profile["candidate_hash"], "claims": claims})


def test_old_name_does_not_split_a_project_in_legacy_profile(profile):
    old = copy.deepcopy(profile)
    del old["materials"]["resume"]
    old["materials"]["primary_fact_ids"] = ["PB", "R"]
    md, _, _ = _resume(old, job("了解MCP"), {"jd_hash": "x", "requirements": []})
    assert "读回文件。" in md and "设计只读MCP" in md
    assert md.count("## MCP只读桥接") == 1 and "旧的别名" not in md


def test_publication_is_all_or_nothing_and_keeps_original(profile, tmp_path, monkeypatch):
    monkeypatch.setattr(editions, "private_path", lambda _: tmp_path)
    monkeypatch.setattr(editions, "write_resume_pdf", lambda blocks, path: path.write_bytes(b"preview"))
    assert len(editions.build_editions(profile, edition="first")["directions"]) == 2
    with pytest.raises(MaterialError, match="保留已有"):
        editions.build_editions(profile, edition="first")
    with pytest.raises(MaterialError):
        editions.build_editions(profile, edition="../escape")
    source = Path(profile["materials"]["resume"]["benchmark"]["path"])
    source.write_text("替换稿", encoding="utf-8")
    with pytest.raises(CandidateError, match="变化"):
        editions.build_editions(profile, edition="second")
    assert not (tmp_path / "second").exists()


def test_duplicate_and_out_of_group_are_rejected(profile, tmp_path, monkeypatch):
    monkeypatch.setattr(editions, "private_path", lambda _: tmp_path)
    monkeypatch.setattr(editions, "write_resume_pdf", lambda blocks, path: path.write_bytes(b"preview"))
    path = Path(profile["_profile_path"])
    raw = json.loads(path.read_text("utf-8"))
    config = raw["materials"]["resume"]["directions"]
    config["qa"]["groups"] = config["ai"]["groups"]
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(MaterialError, match="排序"):
        editions.build_editions(load_candidate(path), edition="repeat")
    assert not (tmp_path / "repeat").exists()
    raw["facts"][-1]["project_id"] = "other"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(MaterialError, match="混用"):
        editions.select(load_candidate(path), {"requirements": []}, "ai")
    raw["facts"][-1]["project_id"] = "project-brain"
    config["ai"]["groups"][0][2] = "PB:42"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(MaterialError, match="已审核表达"):
        editions.select(load_candidate(path), {"requirements": []}, "ai")


def test_secondary_sources_are_rechecked(profile, tmp_path):
    path = Path(profile["_profile_path"])
    raw = json.loads(path.read_text("utf-8"))
    raw["facts"][-1]["supporting_sources"] = [raw["materials"]["resume"]["benchmark"]]
    path.write_text(json.dumps(raw), encoding="utf-8")
    checked = load_candidate(path)
    verify_candidate_current(checked)
    (tmp_path / "previous.md").write_text("changed", encoding="utf-8")
    with pytest.raises(CandidateError):
        verify_candidate_current(checked)


def test_repetitions_do_not_inflate_topic_ranking():
    blocks = [{"fact_id": "X", "text": "按问题检索原文", "topics": ["检索"]}]
    requirement = {"priority": "required", "quote": "掌握检索", "fact_ids": ["X"]}
    assert editions._rank(blocks, [requirement] * 5) == editions._rank(blocks, [requirement])
