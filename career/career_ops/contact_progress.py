"""Private contact history. Messages, attachments and replies are distinct observations."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlparse

from .config import PROJECT_ROOT, private_path
from .store import StateError, canonical_json


LOCAL = timezone(timedelta(hours=8))
SENT = "gmail_resume_sent"
INQUIRY = "gmail_inquiry_sent"
FAILED = "gmail_recipient_failed"


def _time(value):
    if isinstance(value, (float, int)):
        return datetime.fromtimestamp(value, LOCAL)
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise StateError("缺少时区")
    return stamp.astimezone(LOCAL)


def register_email(store, record):
    """Import a checked SENT receipt. No sending, packet approval or delivery inference."""
    inquiry = isinstance(record, dict) and type(record.get("attachment_count")) is int and record["attachment_count"] == 0
    fields = {"message_id", "thread_id", "company", "role_title", "source_url", "location",
              "sent_at", "recipient", "subject"}
    if not inquiry:
        fields.update({"filename", "sha256", "local_file"})
    expected = fields | {"label_ids"} | ({"attachment_count"} if inquiry else set())
    if (not isinstance(record, dict) or set(record) != expected
            or any(not isinstance(record[k], str) or not record[k].strip() for k in fields - {"recipient"})
            or not isinstance(record["label_ids"], list) or "SENT" not in record["label_ids"]
            or "DRAFT" in record["label_ids"]):
        raise StateError("须提供读回的 Gmail 已发凭据、岗位来源与附件信息")
    url = urlparse(record["source_url"])
    addr = record["recipient"]
    recipients = [addr] if isinstance(addr, str) else addr
    if (url.scheme not in ("http", "https") or not url.hostname
            or not re.fullmatch(r"[0-9a-f]{10,32}", record["message_id"])
            or not re.fullmatch(r"[0-9a-f]{10,32}", record["thread_id"])
            or not isinstance(recipients, list) or not recipients
            or any(not isinstance(v, str) or not re.fullmatch(r"[^<>@,;\s]+@[^<>@,;\s]+\.[^<>@,;\s]+", v) for v in recipients)
            or len({v.casefold() for v in recipients}) != len(recipients)
            or (not inquiry and not record["filename"].lower().endswith(".pdf"))):
        raise StateError("邮件标识、招聘收件人、岗位链接或附件类型无效")
    sent_at = _time(record["sent_at"]).isoformat()
    detail = {k: record[k] for k in fields}
    detail.update(sent_at=sent_at)
    if inquiry:
        detail.update(attachment_count=0)
    else:
        pdf = private_path(record["local_file"])
        if (pdf.suffix.lower() != ".pdf" or not pdf.is_file()
                or hashlib.sha256(pdf.read_bytes()).hexdigest() != record["sha256"]):
            raise StateError("附件与本地简历不一致")
        detail.update(local_file=pdf.relative_to(PROJECT_ROOT).as_posix())
    key = "gmail-sent:" + record["message_id"]
    with store.conn:
        store.conn.execute("BEGIN IMMEDIATE")
        prior = store.conn.execute("SELECT opportunity_id,detail_json FROM events WHERE event_key=?", (key,)).fetchone()
        if prior:
            if prior["detail_json"] != canonical_json(detail):
                raise StateError("同一邮件已有不同凭据，保留原记录")
            return {"opportunity_id": prior["opportunity_id"], "created": False}
        observation = {k: record[k] for k in ("company", "role_title", "source_url", "location")}
        observation.update(source_channel="gmail", external_id=record["message_id"], observed_at=sent_at,
                           verification_status="unknown", jd_raw="", risk_flags=["receipt_only"])
        oid = store.ingest_observation(observation, manage_transaction=False)["opportunity_id"]
        store._event(oid, INQUIRY if inquiry else SENT, detail, key=key, occurred_at=sent_at)
    return {"opportunity_id": oid, "created": True}


def register_failure(store, record):
    """A permanent SMTP failure is about one recipient, never an HR reply."""
    keys = {"message_id","thread_id","notice_id","failed_at","recipient","smtp_code"}
    if (not isinstance(record, dict) or set(record) != keys or not all(isinstance(v, str) for v in record.values())
            or not re.fullmatch(r"5[0-9]{2}", record["smtp_code"])
            or not re.fullmatch(r"[0-9a-f]{10,32}", record["notice_id"])
            or record["notice_id"] == record["message_id"]):
        raise StateError("须提供已核对的永久退信、原邮件、时间和失败收件人")
    with store.conn:
        store.conn.execute("BEGIN IMMEDIATE")
        sent = store.conn.execute("SELECT opportunity_id,detail_json FROM events WHERE event_key=?",
                                  ("gmail-sent:" + record["message_id"],)).fetchone()
        if not sent:
            raise StateError("找不到原已发邮件")
        mail = json.loads(sent["detail_json"])
        to = mail["recipient"]
        if (record["thread_id"] != mail["thread_id"] or record["recipient"] not in ([to] if isinstance(to, str) else to)
                or _time(record["failed_at"]) < _time(mail["sent_at"])):
            raise StateError("退信与原信收件人、会话或时间不匹配")
        detail = dict(record, failed_at=_time(record["failed_at"]).isoformat())
        key = "gmail-failed:" + record["notice_id"] + ":" + record["recipient"]
        prior = store.conn.execute("SELECT detail_json FROM events WHERE event_key=?", (key,)).fetchone()
        if prior and prior["detail_json"] != canonical_json(detail):
            raise StateError("退信凭据冲突，已保留原记录")
        if not prior:
            store._event(sent["opportunity_id"], FAILED, detail, key=key, occurred_at=detail["failed_at"])
        return {"opportunity_id":sent["opportunity_id"], "created":not bool(prior)}


def followup_days(sent_day):
    first = sent_day
    for _ in range(2):
        first += timedelta(days=1)
        while first.weekday() >= 5:
            first += timedelta(days=1)
    return first, sent_day + timedelta(days=7)


def _stage(row, today):
    if row.get("delivery_failed"):
        row.update(stage="delivery_failed", next_check=None, checks=[])
        return row
    if not row["sent_at"]:
        row.update(stage=row["response"] or "unknown_time", next_check=None, checks=[])
        return row
    first, last = followup_days(_time(row["sent_at"]).date())
    checked = _time(row["checked_at"]).date() if row["checked_at"] else None
    if row["response"]:
        stage, due = row["response"], None
    elif checked and checked >= last:
        stage, due = "checked_no_visible_reply", None
    else:
        due = last if today >= last or (checked and checked >= first) else first
        stage = "check_due" if due <= today else "waiting"
    row.update(stage=stage, next_check=due.isoformat() if due else None,
               checks=[first.isoformat(), last.isoformat()])
    return row


def _email_rows(store):
    failures = {}
    for event in store.conn.execute("SELECT detail_json FROM events WHERE event_type=?", (FAILED,)):
        d = json.loads(event["detail_json"])
        failures.setdefault(d["message_id"], set()).add(d["recipient"])
    for event in store.conn.execute("SELECT opportunity_id,event_type,detail_json FROM events WHERE event_type IN (?,?)", (SENT, INQUIRY)):
        d = json.loads(event["detail_json"])
        oid = event["opportunity_id"]
        row = {k: d.get(k) for k in ("company", "role_title", "source_url", "sent_at", "filename", "local_file",
                                 "message_id", "thread_id", "location")}
        count = 1 if isinstance(d["recipient"], str) else len(d["recipient"])
        failed = len(failures.get(d["message_id"], set()))
        row.update(channel="gmail", opportunity_id=oid, resume_sent=event["event_type"] == SENT, response=None,
                   checked_at=None, delivery_failed=failed == count, failed_recipients=failed)
        row["notes"] = []
        for contact in store.conn.execute("SELECT interaction_type,occurred_at,content FROM interactions WHERE opportunity_id=? ORDER BY julianday(occurred_at),id", (oid,)):
            typ = contact["interaction_type"]
            stamp = _time(contact["occurred_at"])
            if stamp < _time(d["sent_at"]):
                continue
            if typ == "note":
                row["notes"].append(contact["content"])
                continue
            if typ != "no_response":
                row["response"] = typ
            row["checked_at"] = stamp.isoformat()
        yield row


def _boss_rows(store, batches):
    snapshots = {}
    for r in store.conn.execute("SELECT opportunity_id,payload_json FROM boss_review_snapshots ORDER BY id"):
        d = json.loads(r["payload_json"])
        snapshots[(d.get("account"), d.get("item_id"))] = (r["opportunity_id"], d)
    seen = set()
    for batch in batches:
        for item in batch.get("items", []):
            mid = item.get("sent_message_id")
            key = (item.get("account"), mid)
            if item.get("status") != "sent" or not mid or key in seen:
                continue
            seen.add(key)
            identity = item["identity"]
            oid, snap = snapshots.get((item.get("account"), item["id"]), (None, {}))
            progress = snap.get("progress") or {}
            outcomes = progress.get("outcomes") or {}
            replied = any(m.get("direction") == "hr" and not m.get("failed") and m.get("text")
                          for m in item.get("replies") or [])
            replied = replied or outcomes.get("replied") is True
            confirmed = bool((item.get("resume_sent") or {}).get("message_id")) or outcomes.get("resume_sent") is True
            checks = [v for v in (item.get("replies_at"), progress.get("observed_reply_at"))
                      if isinstance(v, (int, float)) and v >= (item.get("sent_at") or 0)]
            yield dict(company=identity["company"], role_title=identity["job_title"], channel="boss",
                       opportunity_id=oid, message_id=mid, source_url=identity.get("job_url"),
                       sent_at=_time(item["sent_at"]).isoformat() if item.get("sent_at") else None,
                       resume_sent=confirmed,
                       checked_at=_time(max(checks)).isoformat() if checks else None,
                       response="hr_reply" if replied else None, resume_requested=outcomes.get("resume_requested"),
                       interview_signal=outcomes.get("interview"))


def _pending_boss(batches, start, today):
    for batch in batches:
        for item in batch.get("items", []):
            if item.get("status") not in {"partial", "uncertain", "not_sent"}:
                continue
            attempts = [a for a in item.get("attempts", []) if a.get("action") in ("inquiry_contact", "inquiry_send")
                        and a.get("outcome") != "not_clicked" and a.get("time")]
            if not attempts:
                continue
            when = _time(attempts[-1]["time"])
            if not start <= when.date() <= today:
                continue
            identity = item["identity"]
            step = "正文分段待核" if any(a["action"] == "inquiry_send" for a in attempts) else "仅尝试打开沟通，正文未发"
            yield dict(company=identity["company"], role_title=identity["job_title"], source_url=identity.get("job_url"),
                       item_id=item["id"], attempted_at=when.isoformat(), step=step, error_code=item.get("error_code"))


def overview(store, *, since=None, include_boss=False, today=None):
    today = today or datetime.now(LOCAL).date()
    start = date.fromisoformat(since) if since else date.min
    rows = list(_email_rows(store))
    pending = []
    if include_boss:
        source = PROJECT_ROOT.parent.parent / "boss-page-bridge/private/inquiries/state.json"
        if not source.is_file():
            raise StateError("本地 BOSS 回执不可读，不能当成零条")
        batches = json.loads(source.read_text(encoding="utf-8-sig"))["batches"]
        rows.extend(_boss_rows(store, batches))
        pending = list(_pending_boss(batches, start, today))
    rows = [_stage(r, today) for r in rows
            if (start <= _time(r["sent_at"]).date() <= today if r["sent_at"] else not since)]
    rows.sort(key=lambda r: r["sent_at"] or "", reverse=True)
    return {"ok": True, "as_of": today.isoformat(), "since": since, "contacts": len(rows), "pending": pending,
            "employers": len({r["company"].strip().casefold() for r in rows}),
            "resume_sent": sum(r["resume_sent"] for r in rows),
            "failed": sum(bool(r.get("delivery_failed")) for r in rows),
            "not_checked": sum(not r["checked_at"] and not r["response"] and not r.get("delivery_failed") for r in rows),
            "check_due": sum(r["stage"] == "check_due" for r in rows),
            "rows": rows, "note": "按有回执的联系计数。两次检查按周一至周五顺延两天、发送后七天估算。仅核对本地记录，不催发、不判断收件或拒绝。"}
