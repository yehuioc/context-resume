from datetime import date
import hashlib

import pytest

from career_ops.contact_progress import _boss_rows, _pending_boss, _stage, overview, register_email, register_failure
from career_ops.review import render_contacts
from career_ops.store import StateError, Store


def test_sent_mail_is_not_a_reply_or_a_new_packet_approval(tmp_path):
    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(b"%PDF-sample")
    entry = dict(message_id="1020304050607080", thread_id="1020304050607080", label_ids=["SENT"],
                 recipient="hr@company.example", company="测试企业", role_title="应用实习生",
                 source_url="https://company.example/intern", subject="应聘", filename=pdf.name,
                 location="深圳", local_file=str(pdf), sha256=hashlib.sha256(pdf.read_bytes()).hexdigest(),
                 sent_at="2026-12-12T10:00:00+08:00")
    with Store(tmp_path / "history.sqlite3") as db:
        for changed in (dict(label_ids=["DRAFT"]), dict(sha256="a" * 64), dict(recipient="a@x.example,b@y.example")):
            with pytest.raises(StateError):
                register_email(db, {**entry, **changed})
        assert not db.list_opportunities()
        sent = register_email(db, entry)
        assert sent["created"] and not register_email(db, entry)["created"]
        with pytest.raises(StateError):
            register_email(db, {**entry, "role_title":"冲突记录"})
        assert db.funnel()["stages"]["applied"] == 0
        row = overview(db, today=date(2026, 12, 12))["rows"][0]
        assert row["checks"] == ["2026-12-15", "2026-12-19"]
        assert row["stage"] == "waiting" and row["resume_sent"]
        assert overview(db, today=date(2026, 12, 15))["check_due"] == 1
        db.record_interaction(sent["opportunity_id"], "no_response", "本次未见回复",
                              occurred_at="2026-12-15T16:30:00+08:00")
        assert overview(db, today=date(2026, 12, 15))["rows"][0]["next_check"] == "2026-12-19"
        db.record_interaction(sent["opportunity_id"], "hr_reply", "已收到",
                              occurred_at="2026-12-17T16:30:00+08:00")
    with Store(tmp_path / "history.sqlite3") as db:
        row = overview(db, today=date(2026, 12, 20))["rows"][0]
        assert row["stage"] == "hr_reply" and row["next_check"] is None
        assert not overview(db, since="2026-12-13")["rows"]


def test_boss_early_read_and_undated_receipts_are_not_rejections(tmp_path):
    row = dict(id="i1", sent_at=1797069121, sent_message_id="s1", status="sent",
               replies_at=1797069190, replies=[], identity=dict(company="测试企业", job_title="测试实习"))
    items = [row, row, {**row, "sent_message_id":"s2", "status":"uncertain"},
             {**row, "sent_message_id":"s3", "sent_at":None, "replies_at":None}]
    with Store(tmp_path / "history.sqlite3") as db:
        rows = [_stage(x, date(2026,12,16)) for x in _boss_rows(db, [{"items":items}])]
    assert [x["stage"] for x in rows] == ["check_due", "unknown_time"]
    assert not any(x["resume_sent"] or x["response"] for x in rows)


def test_mixed_inquiries_and_unresolved_contacts_do_not_become_pdf_sends(tmp_path, monkeypatch):
    from career_ops import config
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    entry = dict(message_id="1020304050607080", thread_id="0203040506070809", label_ids=["SENT"],
                 recipient="hr@company.example", company="测试企业", role_title="<script>岗位</script>",
                 source_url="https://company.example/intern", subject="咨询", attachment_count=0, location="深圳",
                 sent_at="2026-12-12T10:00:00+08:00")
    with Store(tmp_path / "history.sqlite3") as db:
        for value in (1, False, None):
            with pytest.raises(StateError):
                register_email(db, {**entry, "attachment_count":value})
        with pytest.raises(StateError):
            register_email(db, {**entry, "recipient":[entry["recipient"],entry["recipient"]]})
        # Two explicitly listed recruiters on one message do not inflate the count.
        register_email(db, {**entry, "recipient":[entry["recipient"], "team@company.example"]})
        view = overview(db, since="2026-12-12", today=date(2026,12,12))
    assert view["contacts"] == 1 and view["resume_sent"] == 0
    attempt = dict(id="x", status="uncertain", attempts=[dict(time=1797071898, action="inquiry_contact")],
                   identity=dict(job_title="例子", company="另一家公司"))
    day = date(2026,12,12)
    view["pending"] = list(_pending_boss([{"items":[attempt, {**attempt, "status":"sent"}]}], day, day))
    assert len(view["pending"]) == 1
    html = render_contacts(view, "private/review/test.html").read_text(encoding="utf8")
    assert '应聘咨询' in html and '另一家公司' in html and '2026-12-15' in html
    assert '<script>' not in html and entry["recipient"] not in html
    with pytest.raises(ValueError):
        render_contacts(view, "private/another.html")
    notice = dict(message_id=entry["message_id"], thread_id=entry["thread_id"], notice_id="1234567890ab",
                  recipient=entry["recipient"], smtp_code="550", failed_at="2026-12-12T10:00:02+08:00")
    with Store(tmp_path / "history.sqlite3") as db:
        for bad in ({"smtp_code":"451"}, {"recipient":"elsewhere@company.example"}, {"thread_id":"aa"},
                    {"failed_at":"2026-12-12T09:58:00+08:00"}):
            with pytest.raises(StateError):
                register_failure(db, {**notice, **bad})
        assert register_failure(db, notice)["created"]
        assert not register_failure(db, notice)["created"]
        partial = overview(db, today=date(2026,12,17))
        assert partial["check_due"] == 1 and partial["failed"] == 0
        register_failure(db, {**notice, "recipient":"team@company.example"})
        failed = overview(db, today=date(2026,12,17))
        assert failed["failed"] == 1 and failed["check_due"] == failed["not_checked"] == 0
        assert failed["rows"][0]["response"] is None and failed["rows"][0]["stage"] == "delivery_failed"
