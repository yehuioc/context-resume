"""No network or real recipients. Exercise CLI status and packet approval."""
import io
import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from career_ops import mail_preflight as check
from career_ops.cli import main
from career_ops.editions import compose
from career_ops.matching import assess
from career_ops.pdf import write_resume_pdf
from career_ops.store import StateError, Store
from career_ops.workflow import Workflow
from test_editions import profile
from test_store import observation


@pytest.fixture
def vacancy():
    return observation(role_title="AI 应用实习生", jd_raw="岗位职责\n开发 MCP 检索工具，读取项目原文。\n任职要求\n了解 MCP。")


def render(tmp_path, profile, assessment, key, name="测试岗位.pdf"):
    _, _, blocks = compose(profile, assessment, direction=key)
    pdf = tmp_path / name
    write_resume_pdf(blocks, pdf)
    return {"path": str(pdf), "sha256": check.sha256_bytes(pdf.read_bytes())}


def test_packet_approval_rejects_wrong_content_even_when_digest_matches(profile, tmp_path, vacancy):
    result = assess(dict(vacancy, id=1), profile)
    wrong = render(tmp_path, profile, result, "qa", "AI应用实习生.pdf")
    correct = render(tmp_path, profile, result, "ai")
    store = Mock()
    store.get_opportunity.return_value = {"observation": vacancy}
    store.get_packet.return_value = {"opportunity_id": 1, "packet_digest": "reviewed",
                                     "artifacts": {"resume_pdf": wrong}}
    flow = Workflow(store, profile["_profile_path"])
    with pytest.raises(StateError, match="附件正文"):
        flow.approve(1, actor="测试", expected_digest="reviewed")
    store.approve.assert_not_called()
    store.get_packet.return_value["artifacts"]["resume_pdf"] = correct
    flow.approve(1, actor="测试", expected_digest="reviewed")
    store.approve.assert_called_once()


def test_cli_stop_review_and_checked(profile, tmp_path, vacancy, capsys, monkeypatch):
    # Use the same task topic as the reviewed local-file project.
    path = Path(profile["_profile_path"])
    raw = json.loads(path.read_text("utf-8"))
    next(f for f in raw["facts"] if f["id"] == "H")["topics"].append("本地资料")
    path.write_text(json.dumps(raw), encoding="utf-8")
    profile = check.load_candidate(path)
    db = tmp_path / "test.sqlite3"
    with Store(db) as store:
        oid = store.ingest_observation(vacancy)["opportunity_id"]
    request = {k: vacancy[k] for k in ("company", "role_title", "location", "source_url", "jd_raw")}
    request["recipient"] = "RECRUIT@example.org"
    args = ["--db", str(db), "--candidate", str(profile["_profile_path"]), "mail-preflight", "--request-stdin"]
    def run(path, status):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(dict(request, local_file=path))))
        code = main(args)
        data = json.loads(capsys.readouterr().out)
        assert data.get("status") == status, (data.get("error"), data.get("review"), data.get("reasons"))
        assert data["ok"] == (status == "checked") == (code == 0)
        return data
    wrong = render(tmp_path, profile, {"requirements": []}, "qa", "AI.pdf")["path"]
    right = render(tmp_path, profile, {"requirements": []}, "ai", "正确.pdf")["path"]
    assert run(wrong, "stop")["pdf"]["direction"] == "qa"
    assert run(right, "review")["review"]
    # Simulate an indexed mailbox without opening the user's database.
    index = tmp_path / "index"
    index.mkdir()
    original = check.history
    monkeypatch.setattr(check, "history", lambda *a: original(*a, index_dir=index))
    row = {"message_id": "a"*16, "addr": [check.sha256_bytes(b"another@example.net")],
           "domain": [check.sha256_bytes(b"example.net")]}
    file = index / "seen-mail.jsonl"
    file.write_text(json.dumps(row), encoding="utf-8")
    assert run(right, "review")["reasons"]
    request = {"opportunity_id": oid, "recipient": request["recipient"]}
    assert run(right, "checked")["suggested"] == "ai"
    row["addr"] = [check.sha256_bytes(b"recruit@example.org")]
    row["domain"] = [check.sha256_bytes(b"example.org")]
    file.write_text(json.dumps(row), encoding="utf-8")
    (index / "mail-inspection.jsonl").write_text(json.dumps(
        {"message_id": row["message_id"], "event": {"kind": "bounce"}}), encoding="utf-8")
    blocked = run(right, "stop")
    assert blocked["history"]["same_recipient"] == blocked["history"]["permanent_failures"] == [row["message_id"]]

    changed = observation(role_title=vacancy["role_title"], jd_raw=vacancy["jd_raw"],
                          observed_at="2026-10-01T12:00:00+00:00", verification_status="closed")
    with Store(db) as store:
        assert store.ingest_observation(changed)["opportunity_id"] == oid
    request["recipient"] = "new@example.net"
    assert "存在硬条件冲突" in run(right, "stop")["blocking"]


@pytest.mark.parametrize("title,duty,area", [
    ("测试工程师", "负责电路板调试和硬件测试", "电子硬件"),
    ("技术支持工程师", "参与芯片验证", "电子硬件"),
    ("实习生", "负责嵌入式软件开发", "嵌入式"),
    ("测试工程师", "负责接口测试，不涉及硬件测试", "软件与 AI 测试"),
    ("测试工程师", "协助整理测试报告", "软件与 AI 测试"),
    ("软件测试实习生", "配合硬件测试团队检查软件功能", "软件与 AI 测试"),
    ("内容运营", "撰写电路板调试教程", "内容与产品运营"),
    ("市场营销实习生", "介绍硬件测试服务", "市场营销"),
])
def test_duties_disambiguate_only_generic_roles(title, duty, area):
    from career_ops.role_focus import _area_for_duties
    assert _area_for_duties(title, [(duty, "responsibility"), ("电子信息相关专业", "required"),
                                    ("有电路板调试经验", "bonus")]) == area


@pytest.mark.parametrize("duty,eligible", [
    ("完成单键小板焊接及按键引脚核对", True),
    ("参与硬件联调和主控板接线", True),
    ("负责嵌入式软件开发", False),
    ("配合硬件样机焊接与装配，参与电源拓扑分析", True),
    ("参与嵌入式软件的功能测试", True),
    ("负责底层驱动开发及硬件调试", False),
    ("负责开关电源设计及控制算法", False),
])
def test_keyboard_can_be_relevant_without_proving_design_or_drivers(duty, eligible):
    from career_ops.role_focus import build_guide
    fake = {"facts": [{"kind": "resume_title", "id": "ZM", "project_id": "zmk", "topics": ["固件"]}],
            "materials": {"resume": {"directions": {"electronics": {"groups": [["ZM"]]}}}}}
    result = build_guide(fake, "嵌入式实习生",
                         [{"quote": duty, "priority": "responsibility"},
                          {"quote": "有键盘焊接经验优先", "priority": "bonus"}])
    assert result["direction"] == "electronics"
    assert (result["evidence"] == "example") == eligible
    assert bool(result["evidence_limit"]) != eligible
