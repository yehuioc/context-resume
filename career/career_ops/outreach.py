"""Small, read-only projection of reviewed project facts for a single JD.

Alias navigation proposes evidence; it is not a semantic fit decision or permission
to contact anyone. The existing ledger remains the sole authority.
"""
from __future__ import annotations

import re
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlparse

from .candidate import (CandidateError, _check_source, approved_text, canonical_hash, load_candidate,
                        sha256_bytes, verify_candidate_current)
from .config import PROJECT_ROOT, local_settings
from .matching import _term_present

SCHEMA_VERSION = "career-outreach-evidence-v1"
MAX_FACTS = 6
MAX_JD_CHARS = 50_000
INTRODUCTION_FIELDS = {
    "education": "学校、专业与学历",
    "graduation": "毕业届别",
    "onsite_location": "线下实习地点",
    "weekly_days": "每周可投入天数",
    "duration": "可持续实习时长",
}
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}")
_PRIVATE = re.compile(
    r"[A-Za-z]:[\\/]|\\\\[^\s\\/]+[\\/]|"
    r"(?:self|private|requirements|memory|state)[\\/]|"
    r"(?:^|\s)/(?:Users|home|private|tmp|mnt|workspace|workbench|var)/|"
    r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)|"
    r"(?:api[_ -]?key|bearer|cookie|password|token)\s*[:=]\s*\S+", re.I)


class OutreachEvidenceError(ValueError):
    """An export failed; messages intentionally omit private source paths."""


def _recruiter_url(url: str, candidate: dict) -> str:
    # A Windows drive prefix also matches the "s:/" in https://. Exempt just
    # this scheme on an explicitly reviewed link, never in free-form facts.
    invalid = OutreachEvidenceError("communication_evidence_invalid_public_artifact")
    if not isinstance(url, str) or not re.fullmatch(r"https://[^/\s\\@?#]+(?:/[^\s\\?#]*)?", url):
        raise invalid
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if "." not in host or host.endswith((".localhost", ".local", ".internal")):
        raise invalid
    try:
        addr = ip_address(host)
    except ValueError:
        if not re.search(r"\.[a-z][a-z0-9-]*$", host):
            raise invalid
    else:
        if not addr.is_global:
            raise invalid
    _fragment(url[len("https://"):], candidate, limit=412)
    return url


def _identifier(value: object, candidate: dict) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise OutreachEvidenceError("outreach_evidence_invalid_identifier")
    return _fragment(value, candidate, limit=120)


def _private_values(candidate: dict) -> list[str]:
    identity = candidate["identity"]
    values = [identity.get("name")]
    contact = identity.get("contact", {})
    if isinstance(contact, dict):
        values += [v for k, v in contact.items()
                   if k.lower() in {"name", "email", "phone", "mobile", "tel", "address", "wechat"}]
    return [v for v in values if isinstance(v, str) and len(v.strip()) >= 2]


def _fragment(value: object, candidate: dict, *, limit: int = 420) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise OutreachEvidenceError("outreach_evidence_invalid_or_oversized_fragment")
    if _PRIVATE.search(value) or any(v.casefold() in value.casefold() for v in _private_values(candidate)):
        raise OutreachEvidenceError("outreach_evidence_private_fragment")
    return value


def _fact(candidate: dict, fact: dict, *, project: bool, verified_text: str | None = None) -> dict:
    source = fact["source"]
    result = {
        "fact_id": _identifier(fact["id"], candidate),
        "fact_version": _fragment(fact["version"], candidate, limit=120),
        "text": (_fragment(verified_text, candidate, limit=500) if verified_text is not None
                 else _fragment(approved_text(candidate, fact["id"]), candidate)),
        "source_id": sha256_bytes(source["path"].encode("utf-8")),
        "source_sha256": source["sha256"],
    }
    if project:
        result["project_id"] = _identifier(fact.get("project_id"), candidate)
        result["project_name"] = _fragment(fact.get("project_name"), candidate, limit=120)
    return result


def export_outreach_evidence(jd: str, *, candidate_path: str | Path | None = None,
                             max_facts: int = 4) -> dict:
    """Return only canonical reviewed project sentences, versions and opaque sources.

    All sources and the baseline are verified, including unselected facts. A stale
    unrelated source therefore blocks export instead of silently weakening review.
    No Store, model, browser, network, source refresh or persistent write is used.
    """
    if not isinstance(jd, str) or not jd.strip() or len(jd) > MAX_JD_CHARS:
        raise OutreachEvidenceError("outreach_evidence_invalid_jd")
    if type(max_facts) is not int or not 1 <= max_facts <= MAX_FACTS:
        raise OutreachEvidenceError("outreach_evidence_invalid_limit")
    try:
        candidate = load_candidate(candidate_path)
        verify_candidate_current(candidate)
    except (CandidateError, OSError, TypeError, KeyError, AttributeError, ValueError) as error:
        raise OutreachEvidenceError("outreach_evidence_profile_invalid_or_stale") from error

    # Only reviewed aliases and their declared fact links navigate the ledger.
    # Untrusted JD text is never interpreted as paths, configuration or commands.
    matched = [c for c in candidate.get("capabilities", [])
               if c["status"] in {"direct", "partial"}
               and any(_term_present(a, jd) for a in c["aliases"])]
    project_facts = [f for f in candidate["facts"] if f.get("kind") == "project" and not f.get("resume_only")]
    scores = {f["id"]: sum(f["id"] in c.get("fact_ids", []) for c in matched)
              for f in project_facts}
    # Prefer current approved material ordering on equal relevance. No generic
    # project is inserted merely to make a nonempty opening.
    primary = candidate.get("materials", {}).get("primary_fact_ids", [])
    order = {f["id"]: i for i, f in enumerate(project_facts)}
    def rank(fact: dict) -> tuple:
        return (-scores[fact["id"]],
                primary.index(fact["id"]) if fact["id"] in primary else len(primary),
                order[fact["id"]])

    ranked = sorted((f for f in project_facts if scores[f["id"]]), key=rank)
    # A broad alias such as "恢复" must not pull in another project when the
    # specific project already covers all navigable duties (e.g. SQLite).
    groups: dict[str, list[dict]] = {}
    for fact in ranked:
        groups.setdefault(_identifier(fact.get("project_id"), candidate), []).append(fact)
    coverage = {project: {c["id"] for c in matched
                          if any(f["id"] in c.get("fact_ids", []) for f in facts)}
                for project, facts in groups.items()}
    remaining = set().union(*coverage.values()) if coverage else set()
    projects: list[str] = []
    while remaining and len(projects) < max_facts:
        project = min((p for p in groups if coverage[p] & remaining),
                      key=lambda p: (-len(coverage[p] & remaining), rank(groups[p][0])))
        projects.append(project)
        remaining -= coverage[project]
    # Reserve one fact per required project before filling supporting fragments.
    selected = [groups[p][0] for p in projects]
    for fact in ranked:
        if len(selected) == max_facts:
            break
        if fact["project_id"] in projects and fact not in selected:
            selected.append(fact)
    selected_ids = {f["id"] for f in selected}
    boundary = None
    if selected:
        required = set(candidate.get("materials", {}).get("required_fact_ids", []))
        roles = [f for f in candidate["facts"] if f["id"] in required and f.get("kind") == "role"]
        if len(roles) != 1:
            raise OutreachEvidenceError("outreach_evidence_contribution_boundary_missing_or_ambiguous")
        boundary = _fact(candidate, roles[0], project=False)
    capabilities = [
        {"id": _identifier(c["id"], candidate), "status": c["status"],
         "note": _fragment(c.get("note"), candidate, limit=300),
         "fact_ids": [f["id"] for f in selected if f["id"] in c.get("fact_ids", [])]}
        for c in matched if selected_ids.intersection(c.get("fact_ids", []))]
    gaps = [{"id": _identifier(g["id"], candidate), "status": g["status"],
             "note": _fragment(g.get("note"), candidate, limit=300)}
            for g in candidate.get("gaps", []) if any(_term_present(a, jd) for a in g["aliases"])]
    result = {
        "ok": True, "schema_version": SCHEMA_VERSION,
        "status": "ready" if selected else "no_match",
        "profile_version": _fragment(candidate["version"], candidate, limit=120),
        "profile_sha256": candidate["candidate_hash"],
        "jd_sha256": sha256_bytes(jd.encode("utf-8")),
        "selection_method": "alias_navigation_v1",
        "facts": [_fact(candidate, f, project=True) for f in selected],
        "contribution_boundary": boundary, "matched_capabilities": capabilities, "gaps": gaps,
    }
    # Catch profile/source drift during selection too. Consumers re-export using
    # the exact same JD and limit immediately before using a generated message.
    try:
        verify_candidate_current(candidate)
    except (CandidateError, OSError, TypeError, KeyError, AttributeError, ValueError) as error:
        raise OutreachEvidenceError("outreach_evidence_profile_invalid_or_stale") from error
    result["evidence_digest"] = canonical_hash(result)
    return result


def _initial_public_introduction(candidate: dict, facts: list[dict]) -> dict:
    settings = local_settings()
    setting = settings.get("initial_public_introduction", {})
    if not isinstance(setting, dict) or set(setting) - {"profile_id", "fields", "fact", "support_fact_ids"}:
        raise OutreachEvidenceError("communication_evidence_invalid_initial_introduction")
    configured_profile = (PROJECT_ROOT / settings.get("candidate_profile", "../self/career-profile.json")).resolve()
    if Path(candidate["_profile_path"]) != configured_profile or candidate["profile_id"] != setting.get("profile_id"):
        setting = {}
    fields = setting.get("fields", [])
    if (not isinstance(fields, list) or any(not isinstance(field, str) or field not in INTRODUCTION_FIELDS for field in fields)
            or len(set(fields)) != len(fields)):
        raise OutreachEvidenceError("communication_evidence_invalid_initial_introduction_fields")
    missing = [label for field, label in INTRODUCTION_FIELDS.items() if field not in fields]
    fact = setting.get("fact")
    if missing or fact is None:
        return {"status": "missing", "text": "", "fact_ids": [], "missing": missing or ["首次联系已审原文"]}
    public_ids = {row["fact_id"] for row in facts}
    support = setting.get("support_fact_ids", [])
    if (not isinstance(fact, dict) or set(fact) != {"id", "version", "review_state", "source"}
            or fact.get("review_state") != "reviewed" or fact.get("id") in public_ids
            or not isinstance(support, list) or any(not isinstance(fid, str) or fid not in public_ids for fid in support)
            or len(set(support)) != len(support)):
        raise OutreachEvidenceError("communication_evidence_invalid_initial_introduction_source")
    source = _check_source(fact["source"], Path(candidate["_profile_path"]))
    content = Path(source["resolved_path"]).read_bytes()
    if sha256_bytes(content) != source["sha256"]:
        raise OutreachEvidenceError("communication_evidence_initial_introduction_changed")
    sections = re.split(r"(?m)^## " + re.escape(source["locator"]) + r"[ \t]*\r?$", content.decode("utf-8-sig"))
    if len(sections) != 2:
        raise OutreachEvidenceError("communication_evidence_invalid_initial_introduction_heading")
    text = re.split(r"(?m)^#{1,6} ", sections[1].strip(), maxsplit=1)[0].strip()
    if len(text.splitlines()) != 1:
        raise OutreachEvidenceError("communication_evidence_invalid_initial_introduction_text")
    row = _fact(candidate, {**fact, "source": source}, project=False, verified_text=text)
    row.update(kind="initial_introduction", project_id="profile", project_name="个人已审事实")
    facts.append(row)
    return {"status": "ready", "text": row["text"], "fact_ids": [row["fact_id"], *support], "missing": []}


def export_communication_evidence(request: dict, *, candidate_path=None, with_public_artifacts=True) -> dict:
    """One read-only reviewed catalogue for initial and follow-up writing.

    At the current ledger size, supply the complete approved catalogue so a
    synonym or a named old project cannot disappear at an alias prefilter.
    Selection is a semantic writing decision, never an approval of new facts.
    Unreviewed archives, detailed drafts and contact fields are not inspected.
    """
    if (not isinstance(request, dict) or set(request) != {"purpose", "jd", "questions", "previous_fact_ids"}
            or request["purpose"] not in {"initial", "followup"}
            or not isinstance(request["jd"], str) or len(request["jd"]) > MAX_JD_CHARS
            or any(not isinstance(request[k], list) or len(request[k]) > 100
                   or any(not isinstance(s, str) or len(s) > 2000 for s in request[k])
                   for k in ("questions", "previous_fact_ids"))):
        raise OutreachEvidenceError("communication_evidence_invalid_request")
    try:
        candidate = load_candidate(candidate_path)
        verify_candidate_current(candidate)
        facts = []
        for fact in candidate["facts"]:
            if fact.get("resume_only"):
                continue
            try:
                row = _fact(candidate, fact, project=fact.get("kind") == "project")
            except OutreachEvidenceError as error:
                # The owner has reviewed the original for use in career tools.
                # PII or path-bearing rows may still be unsuitable for the
                # external writing projection. Omit the entire row.
                if str(error) != "outreach_evidence_private_fragment":
                    raise
                continue
            row["kind"] = _fragment(fact.get("kind", "fact"), candidate, limit=100)
            row.setdefault("project_id", "profile")
            row.setdefault("project_name", "个人已审事实")
            facts.append(row)
        if not facts or len(facts) > 100:
            raise OutreachEvidenceError("communication_evidence_catalogue_limit")
        # No inferred public URLs: a reviewed fact can optionally carry a
        # separately approved recruiting artifact and a precise viewing hint.
        artifacts = []
        safe_ids = {f['fact_id'] for f in facts}
        for fact in (f for f in candidate["facts"] if with_public_artifacts and f['id'] in safe_ids):
            for link in fact.get("public_artifacts", []):
                if (not isinstance(link, dict) or link.get("review_state") != "reviewed"
                        or link.get("audience") != "recruiter"):
                    continue
                url = _recruiter_url(link.get("url", ""), candidate)
                artifacts.append({"fact_id": fact["id"], "url": url,
                                  "view_hint": _fragment(link.get("view_hint"), candidate)})
        required = set(candidate.get("materials", {}).get("required_fact_ids", []))
        roles = [f for f in facts if f["kind"] == "role"]
        roles.sort(key=lambda f: f['fact_id'] not in required)
        result = {"ok": True, "schema_version": "career-communication-evidence-v2", "status": "ready",
                  "profile_version": _fragment(candidate["version"], candidate, limit=120),
                  "profile_sha256": candidate["candidate_hash"], "jd_sha256": sha256_bytes(request["jd"].encode()),
                  "request_sha256": canonical_hash(request), "selection_method": "reviewed_catalogue_v2",
                  "facts": facts, "contribution_boundary": roles,
                  "public_artifacts": artifacts,
                  "matched_capabilities": [], "gaps": [],
                  "missing_previous_fact_ids": [fid for fid in request["previous_fact_ids"]
                                                if fid not in safe_ids]}
        if request["purpose"] == "initial":
            result["public_introduction"] = _initial_public_introduction(candidate, facts)
            if len(facts) > 100:
                raise OutreachEvidenceError("communication_evidence_catalogue_limit")
        verify_candidate_current(candidate)
    except (CandidateError, OSError, TypeError, KeyError, AttributeError, ValueError) as error:
        if isinstance(error, OutreachEvidenceError):
            raise
        raise OutreachEvidenceError("communication_evidence_profile_invalid_or_stale") from error
    result["evidence_digest"] = canonical_hash(result)
    return result
