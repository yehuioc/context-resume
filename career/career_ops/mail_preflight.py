"""Read-only checks of the proposed recipient, real PDF text and current role.

This module never sends or approves. A receipt, an archived sent-message index
and a conversation snapshot are different types of evidence.
"""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from contextlib import closing
from pathlib import Path
from urllib.parse import urlparse

from .candidate import load_candidate, sha256_bytes, verify_candidate_current
from .config import private_path
from .contact_progress import FAILED, INQUIRY, SENT
from .editions import compose, directions, select
from .matching import assess, verify_requirement_offsets
from .materials import verify_claim_audit
from .pdf import inspect_pdf
from .store import DEFAULT_DB, StateError


def _text(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value))


def _layout(blocks):
    # resume_page puts availability in the header before any public links.
    first = {"title", "target", "contact"}
    layout = sorted(blocks, key=lambda b: 0 if b["kind"] in first else
                    1 if b["kind"] == "availability" else 2)
    return _text("".join(("•" if b["kind"] == "bullet" else "") + b["text"] for b in layout))


def match_edition(path, candidate, assessment):
    """Compare all rendered text, including contacts, numbers and punctuation."""
    pdf = private_path(path)
    if not pdf.is_file() or pdf.suffix.lower() != ".pdf":
        raise StateError("指定的 private 简历 PDF 不存在")
    digest = sha256_bytes(pdf.read_bytes())
    parsed = inspect_pdf(pdf)
    if digest != sha256_bytes(pdf.read_bytes()):
        raise StateError("检查中附件发生变化")
    actual = _text(parsed["text"])
    if not actual:
        raise StateError("附件没有可核对的文字层")
    result = {"sha256": digest, "page_count": parsed["page_count"], "direction": None,
              "projects": [], "form": "unrecognized"}
    if parsed["page_count"] != 1:
        return result
    for key in directions(candidate):
        for label, check in (("edition", {"requirements": []}), ("tailored", assessment)):
            _, claims, blocks = compose(candidate, check, direction=key)
            if _layout(blocks) != actual:
                continue
            verify_claim_audit(candidate, {"candidate_hash": candidate["candidate_hash"], "claims": claims})
            result.update(direction=key, form=label,
                          projects=[b["project_id"] for b in blocks if b["kind"] == "project"])
            return result
    return result


def verify_job_pdf(candidate, assessment, artifact):
    """Enforce the approved job version, including project order and title."""
    pdf = private_path(artifact["path"])
    if not pdf.is_file() or pdf.suffix.casefold() != ".pdf":
        raise StateError("材料包缺少岗位版 PDF")
    if sha256_bytes(pdf.read_bytes()) != artifact["sha256"]:
        raise StateError("材料包文件已修改或丢失：resume_pdf")
    _, claims, expected = compose(candidate, assessment)
    verify_claim_audit(candidate, {"candidate_hash": candidate["candidate_hash"], "claims": claims})
    rendered = inspect_pdf(pdf)
    if (rendered["page_count"] != 1 or _text(rendered["text"]) != _layout(expected)
            or sha256_bytes(pdf.read_bytes()) != artifact["sha256"]):
        raise StateError("附件正文与当前岗位应选简历不一致，请按该岗位重新生成材料包")


def _json_rows(path):
    if path.is_file():
        with path.open(encoding="utf-8-sig") as stream:
            for line in stream:
                if line.strip():
                    yield json.loads(line)


def _company(value):
    return re.sub(r"(?:股份有限责任公司|股份有限公司|有限责任公司|有限公司)$", "", _text(value).casefold())


def history(db, recipient, company, digest, *, index_dir=None):
    """An address match is stronger than sharing a domain or company name."""
    addr = recipient.casefold()
    domain = addr.rsplit("@", 1)[1]
    key, host = (sha256_bytes(s.encode()) for s in (addr, domain))
    seen, domains, rejected, names, pdfs = set(), set(), set(), set(), set()
    db = Path(db).resolve()
    if not db.is_file():
        raise StateError("未找到联系记录库，无法核对重复投递")
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        for typ, raw in conn.execute("SELECT event_type, detail_json FROM events WHERE event_type IN (?,?,?)",
                                     (SENT, INQUIRY, FAILED)):
            data = json.loads(raw)
            msg, recipients = data["message_id"], data["recipient"]
            recipients = [recipients] if isinstance(recipients, str) else recipients
            addresses = {a.casefold() for a in recipients}
            if typ == FAILED:
                if addr in addresses:
                    rejected.add(msg)
                continue
            if addr in addresses:
                seen.add(msg)
            if any(a.endswith("@" + domain) for a in addresses):
                domains.add(msg)
            if data.get("sha256") == digest:
                pdfs.add(msg)
        for oid, name in conn.execute(
                "SELECT id, company FROM opportunities o WHERE "
                "EXISTS (SELECT 1 FROM applications WHERE opportunity_id=o.id) OR "
                "EXISTS (SELECT 1 FROM events WHERE opportunity_id=o.id AND event_type IN (?,?)) OR "
                "EXISTS (SELECT 1 FROM boss_review_snapshots WHERE opportunity_id=o.id)", (SENT, INQUIRY)):
            if _company(name) == _company(company):
                names.add(oid)
    if index_dir is None and db == DEFAULT_DB.resolve():
        index_dir = private_path("private/market-research")
    coverage, verified, prior_label, event_kinds = 0, 0, None, set()
    if index_dir is not None:
        singles = set()
        for row in _json_rows(index_dir / "seen-mail.jsonl"):
            mid = row["message_id"]
            coverage += 1
            if key in row["addr"]:
                seen.add(mid)
                if len(row["addr"]) == 1:
                    singles.add(mid)
            if host in row["domain"]:
                domains.add(mid)
        for row in _json_rows(index_dir / "mail-inspection.jsonl"):
            mid = row["message_id"]
            if row.get("digest"):
                verified += 1
                if row["digest"] == digest:
                    pdfs.add(mid)
                    prior_label = row["pdf"]
            if mid in seen and row.get("event"):
                kind = row["event"]["kind"]
                event_kinds.add(kind)
                if kind == "bounce" and mid in singles:
                    rejected.add(mid)
    if domain in {"qq.com", "163.com", "gmail.com", "outlook.com", "126.com", "hotmail.com",
                  "foxmail.com", "yeah.net", "sina.com", "139.com"}:
        domains.clear()
    return {"index_size": coverage, "verified_pdfs": verified, "same_recipient": sorted(seen),
            "same_domain_others": len(domains - seen), "same_employer_ids": sorted(names),
            "permanent_failures": sorted(rejected), "same_pdf_sent": len(pdfs),
            "prior_label": prior_label, "events": sorted(event_kinds)}


def _current_job(db, oid):
    if type(oid) is not int or oid < 1 or not Path(db).is_file():
        raise StateError("请输入已登记的岗位编号")
    with closing(sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        row = conn.execute(
            "SELECT v.payload_json, r.verification_status, r.jd_hash, r.id "
            "FROM opportunities o JOIN jd_revisions r ON r.id=o.current_revision_id "
            "JOIN observations v ON v.opportunity_id=o.id AND v.revision_id=r.id "
            "WHERE o.id=? ORDER BY v.observed_at DESC,v.id DESC LIMIT 1", (oid,)).fetchone()
    if not row:
        raise StateError("找不到该岗位的当前原文")
    job = json.loads(row[0])
    job.update(id=oid, verification_status=row[1], jd_hash=row[2], revision_id=row[3])
    return job


def preflight(record, *, db=DEFAULT_DB, candidate_path=None):
    required = {"company", "role_title", "jd_raw", "source_url", "recipient", "local_file", "location"}
    if isinstance(record, dict) and set(record) == {"opportunity_id", "recipient", "local_file"}:
        job = _current_job(db, record["opportunity_id"])
        record = {k: record[k] if k in record else job.get(k) for k in required}
    else:
        job = None
    if (not isinstance(record, dict) or set(record) != required
            or any(not isinstance(v, str) or not v.strip() for v in record.values())):
        raise StateError("需单个岗位、地点、招聘来源、收件地址与实际 PDF 路径")
    source = urlparse(record["source_url"])
    if (source.scheme not in {"https", "http"} or not source.hostname or source.username
            or not re.fullmatch(r"[^<>@,;\s]+@[^<>@,;\s]+\.[^<>@,;\s]+", record["recipient"])):
        raise StateError("原招聘网址或单个收件地址格式有误")
    candidate = load_candidate(candidate_path)
    verify_candidate_current(candidate)
    assessment = assess(job or {k: record[k] for k in ("company", "role_title", "jd_raw", "location")}, candidate)
    verify_requirement_offsets(assessment, record["jd_raw"])
    suggested, _ = select(candidate, assessment)
    guide = assessment.get("application_guide") or {}
    pdf = match_edition(record["local_file"], candidate, assessment)
    prior = history(db, record["recipient"], record["company"], pdf["sha256"])
    verify_candidate_current(candidate)
    stop, review = [], []
    if job and _current_job(db, job["id"]) != job:
        stop.append("核对期间岗位发生变化，请重新核对")
    if prior["permanent_failures"]:
        stop.append("此地址已有永久退信，重新核对招聘渠道")
    if prior["same_recipient"]:
        stop.append("同一收件地址已有联系记录，先核对原会话")
    if prior["same_employer_ids"] or prior["same_domain_others"]:
        review.append("在其他渠道、相同单位或公司域名下发现记录，核实是否同一岗位")
    if not prior["index_size"]:
        review.append("只查到本地登记范围，未加载历史邮箱索引")
    if not pdf["direction"]:
        stop.append("附件全文与当前已审表达生成的版本不一致，重新选稿或逐项复核")
    elif pdf["direction"] != suggested:
        stop.append("附件正文方向与岗位推荐方向不同，核对项目后再发")
    if guide.get("excluded"):
        stop.append("方向不在本轮投递范围内")
    if assessment["hard_conflicts"]:
        stop.append("存在硬条件冲突")
    if not guide or guide.get("evidence") != "example":
        review.append("暂无可直接对应工作的项目，先核对具体职责")
    elif guide["projects"][0]["project_id"] not in pdf["projects"]:
        review.append("最贴近职责的项目未出现在附件中")
    elif pdf["projects"] and guide["projects"][0]["project_id"] != pdf["projects"][0]:
        review.append("简历开头未展示最贴合的项目，核对是否重排")
    if assessment["unknown_required"] or assessment["explicit_gaps"]:
        review.append("存在尚未确认的条件或能力差距")
    status = "stop" if stop else "review" if review else "checked"
    return {"ok": status == "checked", "status": status,
            "opportunity_id": job["id"] if job else None, "revision_id": job["revision_id"] if job else None,
            "suggested": suggested, "pdf": pdf, "history": prior, "blocking": stop, "review": review,
            "guide": guide, "decision": assessment["decision"], "jd_hash": assessment["jd_hash"],
            "reasons": list(dict.fromkeys(x.get("reason", x.get("quote", "")) for x in
                                         assessment["hard_conflicts"] + assessment["U"])),
            "boundary": "仅核对本地证据。仍需确认当前招聘、收件地址、会话和拟发正文。此检查不会批准或发送。"}
