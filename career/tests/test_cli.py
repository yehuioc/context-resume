import json
import os
from pathlib import Path
import subprocess
import sys

from career_ops.candidate import DEFAULT_PROFILE, PROJECT_ROOT, load_candidate
from career_ops import config


def run_status(tmp_path, *arguments, environment=None):
    result = subprocess.run(
        [sys.executable, "-B", "-m", "career_ops", "--db", str(tmp_path / "state.sqlite3"), *arguments, "status"],
        cwd=PROJECT_ROOT, env=environment, capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return json.loads(result.stdout)


def test_mail_receipts_accept_utf8_with_or_without_bom_and_replay_once(tmp_path):
    db = tmp_path / "external.sqlite3"
    record = dict(message_id="1020304050607080", thread_id="1020304050607080",
                  label_ids=["SENT"], company="示例", role_title="实习", location="广州",
                  source_url="https://example.org/jobs", subject="实习咨询", attachment_count=0,
                  recipient="jobs@example.org", sent_at="2026-12-07T11:00:00+08:00")
    failure = dict(message_id=record["message_id"], thread_id=record["thread_id"],
                   notice_id="1020304050607081", failed_at="2026-12-07T11:05:00+08:00",
                   recipient=record["recipient"], smtp_code="550")
    for action, value in [("record-sent-email", record), ("record-email-failure", failure)]:
        for encoding, created in [("utf-8-sig", True), ("utf-8", False)]:
            result = subprocess.run(
                [sys.executable, "-B", "-m", "career_ops", "--db", str(db), action, "--receipt-stdin"],
                input=json.dumps(value, ensure_ascii=False).encode(encoding),
                cwd=PROJECT_ROOT, capture_output=True)
            data = json.loads(result.stdout)
            assert result.returncode == 0 and data["ok"] and data["created"] is created, data


def test_status_reports_actual_default_and_explicit_fact_sources(tmp_path):
    assert Path(run_status(tmp_path)["candidate_authority"]) == DEFAULT_PROFILE
    example = PROJECT_ROOT / "examples/career-profile.json"
    assert Path(run_status(tmp_path, "--candidate", str(example))["candidate_authority"]) == example


def test_standalone_example_overrides_machine_config_without_real_data(tmp_path):
    example = PROJECT_ROOT / "examples/career-profile.json"
    environment = dict(os.environ, CAREER_WORKSPACE_ROOT=str(PROJECT_ROOT), CAREER_OPS_CANDIDATE=str(example))
    assert Path(run_status(tmp_path, environment=environment)["candidate_authority"]) == example
    assert load_candidate(example)["example_only"] is True


def test_private_configuration_resolves_paths_and_environment_wins(tmp_path, monkeypatch):
    settings = tmp_path / "local-config.json"
    settings.write_text(json.dumps({"candidate_profile": "facts/profile.json"}), encoding="utf-8")
    monkeypatch.setattr(config, "LOCAL_CONFIG", settings)
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    monkeypatch.delenv("CAREER_OPS_CANDIDATE", raising=False)
    assert config.configured_path("candidate_profile", "unused", "CAREER_OPS_CANDIDATE") == tmp_path / "facts/profile.json"
    monkeypatch.setenv("CAREER_OPS_CANDIDATE", str(tmp_path / "other.json"))
    assert config.configured_path("candidate_profile", "unused", "CAREER_OPS_CANDIDATE") == tmp_path / "other.json"
