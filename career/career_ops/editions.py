"""One reviewed sentence library for both the job packet and the print editions."""
from __future__ import annotations

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from .candidate import (_check_source, approved_text, sha256_bytes, verify_candidate_current)
from .config import private_path
from .matching import _term_present
from .materials import (MATERIAL_VERSION, MaterialError, _claim, _md, _safe_label,
                        _url, _write, verify_claim_audit)
from .pdf import write_resume_pdf


def directions(candidate):
    specs = candidate["materials"].get("resume", {}).get("directions")
    if not isinstance(specs, dict) or not specs:
        raise MaterialError("当前事实库没有已校准的简历方向")
    return {key: item["target"] for key, item in specs.items()}


def _direction(config, assessment):
    """Title picks a reading angle, never creates qualifications or new evidence."""
    title = assessment.get("job_title", "")
    primary = re.split(r"[（(]", title)[0]
    specs = config["directions"]
    guided = (assessment.get("application_guide") or {}).get("direction")
    if guided in specs:
        return guided
    for phrase in (primary, title):
        hits = [(len(word), key) for key, spec in specs.items() for word in spec["titles"]
                if _term_present(word, phrase) or _term_present(word, re.sub(r"\s+", "", phrase))]
        if hits:
            return max(hits)[1]
    quotes = " ".join(r["quote"] for r in assessment["requirements"])
    return max(specs, key=lambda k: sum(_term_present(w, quotes) for w in specs[k]["terms"]))


def _rank(group, requirements):
    # Deduplicate repeated requirements and job terms. They are not extra evidence.
    ids = {b["fact_id"] for b in group}
    text = "".join(b["text"] for b in group)
    evidence, topics = {}, {}
    for r in requirements:
        weight = 3 if r["priority"] == "required" else 1
        # An exact topic can guide presentation even when it is only a simulated
        # case. It cannot add facts to eligibility, greeting or employer evidence.
        hits = frozenset(ids.intersection(r.get("fact_ids", [])))
        if hits:
            evidence[hits] = max(weight, evidence.get(hits, 0))
        for word in group[0]["topics"]:
            if _term_present(word, r["quote"]) and _term_present(word, text):
                topics[word] = max(weight, topics.get(word, 0))
    return sum(evidence.values()) + 2 * sum(topics.values())


def select(candidate, assessment, direction=None):
    """Roles choose distinct project versions. Real requirements can promote alternates."""
    config = candidate["materials"]["resume"]
    options = directions(candidate)
    key = direction or _direction(config, assessment)
    if key not in options:
        raise MaterialError("无法识别简历方向，可选 " + ", ".join(options))
    spec = config["directions"][key]
    known = {f["id"]: f for f in candidate["facts"]}

    def line(kind, ref, expected):
        fid, sep, index = ref.partition(":")
        fact = known.get(fid)
        if not fact or fact["kind"] != expected:
            raise MaterialError(f"{ref} 缺失或不属于 {expected}")
        variant = None
        if sep:
            if not re.fullmatch(r"[1-9]\d*", index) or int(index) > len(fact["approved_variants"]):
                raise MaterialError(f"没有这条已审核表达 {ref}")
            variant = fact["approved_variants"][int(index)-1]
        text = approved_text(candidate, fid, variant)
        if "\n" in text or "\r" in text or not text.strip():
            raise MaterialError(f"简历字段必须为非空单行 {ref}")
        block = {"kind": kind, "fact_id": fid, "text": text}
        if fact.get("project_id"):
            block["project_id"] = fact["project_id"]
        return block

    top = [line("availability", config["availability"], "availability"),
           {"kind": "heading", "text": "教育背景"},
           line("school", config["education"][0], "education"),
           line("course", config["education"][1], "coursework"),
           {"kind": "heading", "text": "专业技能"}]
    top.extend(line("skill", ref, "skill") for ref in spec["skills"])
    top.extend([line("skill", config["collaboration"], "role"),
                {"kind": "heading", "text": "项目经历"}])
    projects = {}
    for refs in spec["groups"]:
        if len(refs) < 4:
            raise MaterialError("每项经历须有标题、分工与至少两条已审核的项目表达")
        heading = line("project", refs[0], "resume_title")
        pid = heading.get("project_id")
        if not pid or pid in projects:
            raise MaterialError(f"项目缺少标识或重复出现 {pid}")
        heading["topics"] = known[refs[0]].get("topics", [])
        group = [heading, line("meta", refs[1], "resume_meta")]
        group.extend(line("bullet", ref, "project") for ref in refs[2:])
        if any(b.get("project_id") != pid for b in group):
            raise MaterialError(f"项目 {pid} 混用了其他项目的证据")
        if len(set(b["fact_id"] for b in group)) != len(group):
            raise MaterialError(f"项目 {pid} 重复使用同一事实")
        projects[pid] = group
    limit = spec["limit"]
    if type(limit) is not int or not 0 < limit <= len(projects):
        raise MaterialError("项目数量配置无效")
    # E.g. evidence of general software tests must not displace circuit work
    # in a hardware edition. Rank within the configured domain first.
    primary = set(spec.get("priority_projects", []))
    if not primary.issubset(projects):
        raise MaterialError("方向优先项目不在可选项目中")
    guide = assessment.get("application_guide") or {}
    task_rank = {e["project_id"]: i for i, e in enumerate(guide.get("projects", []))}
    groups = sorted(projects.values(), key=lambda g: (
        g[0]["project_id"] not in primary,
        task_rank.get(g[0]["project_id"], len(task_rank)),
        -_rank(g, assessment["requirements"])))
    return key, top + [b for group in groups[:limit] for b in group]


def compose(candidate, assessment, direction=None):
    key, content = select(candidate, assessment, direction)
    target = _safe_label(assessment.get("job_title") or directions(candidate)[key])
    identity = candidate["identity"]
    contact = identity["contact"]
    blocks = [{"kind": "title", "text": identity["name"], "direction": key},
              {"kind": "target", "text": target},
              {"kind": "contact", "text": "  |  ".join(str(contact[k]) for k in ("phone", "email") if contact.get(k))}]
    for field, label in [("github", "GitHub"), ("portfolio", "作品集")]:
        url = _url(contact.get(field))
        if url:
            blocks.append({"kind": "link", "text": label + "  " + url, "url": url})
    blocks.extend(content)
    claims, lines = [], []
    for b in blocks:
        kind, text = b["kind"], b["text"]
        if "fact_id" in b:
            claims.append(_claim(candidate, b["fact_id"], text, surface="resume",
                                 position=b.get("project_id", kind)))
        if kind == "link":
            lines.append(_md(text.split()[0]) + "  <" + b["url"] + ">")
        elif kind in {"bullet", "skill"}:
            label, sep, body = text.partition("　")
            if not sep or not label or not body:
                raise MaterialError("缺少字段名称或正文 " + b["fact_id"])
            lines.append(("- " if kind == "bullet" else "") + "**" + _md(label) + "**　" + _md(body))
        else:
            prefix = {"title": "# ", "heading": "## ", "project": "### "}.get(kind, "")
            lines.append(prefix + _md(text))
    return "\n\n".join(lines) + "\n", claims, blocks


def comparison(candidate, blocks):
    """Show the actual prior text alongside the selected copy, outside recruiter files."""
    config = candidate["materials"]["resume"]
    source = _check_source(config["benchmark"], Path(candidate["_profile_path"]))
    raw = Path(source["resolved_path"]).read_bytes()
    if sha256_bytes(raw) != source["sha256"]:
        raise MaterialError("比较稿已变化")
    parts = re.split(r"(?m)^### ", raw.decode("utf-8-sig"))[1:]
    previous = {p.split("｜")[0].strip(): p.strip() for p in parts}
    if not previous or len(previous) != len(parts):
        raise MaterialError("对照稿没有可唯一识别的项目标题")
    key = blocks[0]["direction"]
    lines = ["# 简历选材与逐项目对照", "", "应聘方向　" + _md(blocks[1]["text"]), "",
             config["directions"][key]["focus"], "",
             f"对照稿　{source['locator']}　`{source['path']}`", "",
             "只供本人复核。检查每段能否讲清使用问题、个人判断、技术实现和可核实结果。", ""]
    facts = {f["id"]: f for f in candidate["facts"]}
    for b in blocks:
        if b["kind"] == "project":
            anchor = facts[b["fact_id"]].get("benchmark_project")
            lines.extend(["", "## " + b["text"].split("　")[0], ""])
            if anchor:
                if anchor not in previous:
                    raise MaterialError(f"旧项目无法对应 {anchor}")
                old = previous.pop(anchor)
                lines.extend(["**原稿**", "", *["> " + line for line in old.splitlines()], ""])
            else:
                lines.extend(["对照稿未收录此项目。", ""])
            note = facts[b["fact_id"]].get("review_hint")
            if note:
                lines.extend(["**核对重点**　" + note, ""])
            lines.extend(["**本次选用**", ""])
        elif b["kind"] in ("meta", "bullet"):
            lines.append("- " + b["text"] + "  `" + b["fact_id"] + "`")
        if b["kind"] == "meta":
            lines.append("")
    if previous:
        lines.extend(["", "## 本方向未选用的旧项目", "", "、".join(previous)])
    return "\n".join(lines) + "\n"


def _safe_name(value):
    if (not re.fullmatch(r"[\w .()（）+-]{1,96}", value) or value.startswith(".")
            or value.endswith((".", " ")) or Path(value).is_reserved()):
        raise MaterialError("请使用普通文件名，不包含路径或保留字符")
    return value


def build_editions(candidate, direction=None, edition=None):
    verify_candidate_current(candidate)
    options = directions(candidate)
    base = private_path("private/resume-previews")
    base.mkdir(parents=True, exist_ok=True)
    label = edition or candidate["version"] + ("-" + direction if direction else "")
    dest = base / _safe_name(label)
    if dest.exists():
        raise MaterialError("保留已有简历，请用 --edition 指定未使用的目录名")
    results, copies = {}, set()
    with TemporaryDirectory(prefix=".building-", dir=base) as tmp:
        draft = Path(tmp)
        for key in ([direction] if direction else options):
            md, claims, blocks = compose(candidate, {"requirements": []}, key)
            fingerprint = tuple(sorted(b["text"] for b in blocks if b["kind"] == "bullet"))
            if fingerprint in copies:
                raise MaterialError("不同方向只换了标题或排序，请按岗位重选项目成果")
            copies.add(fingerprint)
            education = candidate["identity"].get("education", {})
            stem = _safe_name("-".join(filter(None, [candidate["identity"]["name"],
                              education.get("institution"), str(education["graduation_year"]) + "届"
                              if education.get("graduation_year") else "", options[key].replace(" ", "")])))
            pdf = draft / (stem + ".pdf")
            if pdf.exists():
                raise MaterialError("方向文件名冲突")
            review = draft / "本人复核"
            review.mkdir(exist_ok=True)
            _write(review / (stem + "-对照.md"), comparison(candidate, blocks))
            _write(draft / (stem + ".md"), md)
            audit = {"candidate_hash": candidate["candidate_hash"], "material_version": MATERIAL_VERSION,
                     "benchmark": candidate["materials"]["resume"]["benchmark"], "claims": claims}
            verify_claim_audit(candidate, audit)
            _write(review / (stem + "-依据.json"), json.dumps(audit, ensure_ascii=False, indent=2))
            result = write_resume_pdf(blocks, pdf)
            results[key] = {"path": str(dest / pdf.name), "projects": [
                b["project_id"] for b in blocks if b["kind"] == "project"], "pdf": result}
        verify_candidate_current(candidate)
        draft.rename(dest)
    return {"ok": True, "directory": str(dest), "directions": results}
