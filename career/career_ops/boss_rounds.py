"""Derive bounded, source-linked review rounds from new observed messages."""
from __future__ import annotations

import json
import re
from .boss_screening import PAYMENT, _message_evidence, affirmative_clauses
from .store import canonical_json, digest, now_iso


SCHEMA = """
CREATE TABLE IF NOT EXISTS boss_review_rounds (
 id INTEGER PRIMARY KEY, source_key TEXT NOT NULL, snapshot_id INTEGER NOT NULL REFERENCES boss_review_snapshots(id),
 evidence_digest TEXT NOT NULL UNIQUE, payload_json TEXT NOT NULL, findings_json TEXT NOT NULL,
 created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS boss_round_source ON boss_review_rounds(source_key,id);
CREATE TRIGGER IF NOT EXISTS immutable_boss_round_update BEFORE UPDATE ON boss_review_rounds
 BEGIN SELECT RAISE(ABORT,'immutable boss review round'); END;
CREATE TRIGGER IF NOT EXISTS immutable_boss_round_delete BEFORE DELETE ON boss_review_rounds
 BEGIN SELECT RAISE(ABORT,'immutable boss review round'); END;
"""

MAX_CONTEXT_MESSAGES = 16
MAX_CONTEXT_CHARS = 4500
CLOSED = re.compile(r'(?:这个|该|本)(?:岗位|职位).{0,8}(?:已经?招满|不再招聘|暂时不招|已停止招聘|已经关闭)')
DIRECT_DECLINE = re.compile(r'这边(?:不考虑|无法继续推进)|我们(?:暂不考虑|没法推进)')


def _messages(conversation):
    return [m for m in conversation if m.get('id') and m.get('text') and m.get('direction') in {'me', 'hr'}
            and not m.get('failed') and m.get('sent_state') != 'legacy_hr_fragment']


def _key(message):
    return message['direction'], message.get('same_message_as') or message['id']


def _analysis(record, new):
    experiences, findings = [], []
    for message in new:
        if message['direction'] != 'hr':
            continue
        evidence = [_message_evidence(message)]
        for clause in affirmative_clauses(message['text']):
            if PAYMENT.search(clause):
                title = '当前 HR 原话出现入职前费用要求，先核实对方身份及费用依据'
                findings.append({'severity': 'hold', 'scope': 'hr', 'code': 'suspected_payment', 'message': title, 'evidence': evidence})
                experiences.append({'kind': 'risk', 'text': '遇到入职前收费要求时，先核实身份和费用依据', 'evidence': evidence})
            if not re.search(r'[?？]|如果|是否', clause) and (CLOSED.search(clause) or DIRECT_DECLINE.search(clause)):
                title = 'HR 原话显示当前交流或该岗位已明确无法推进'
                findings.append({'severity': 'block', 'scope': 'job' if CLOSED.search(clause) else 'hr', 'code': 'observed_closed',
                                  'message': title, 'evidence': evidence})
                experiences.append({'kind': 'closed', 'text': '将明确关闭或拒绝的原话与对应岗位和联系人一起留存', 'evidence': evidence})
        for row in record.get('differences', []):
            if row.get('hr', {}).get('id') != message['id']:
                continue
            experiences.append({'kind': 'jd_difference', 'text': '把实际职责或招聘条件与原始 JD 对照后再决定是否推进',
                                'evidence': [row['jd'], {**evidence[0], 'quote': row['hr']['quote']}]})
    return _merge_experiences(experiences), list({digest(f): f for f in findings}.values())


def _merge_experiences(experiences):
    # One experience can cite multiple firsthand observations in this round.
    unique = {}
    for item in experiences:
        current = unique.setdefault(item['kind'], {**item, 'evidence': []})
        current['evidence'].extend(e for e in item['evidence'] if e not in current['evidence'])
    return list(unique.values())


def register_rounds(store, record, previous, source_key, snapshot_id):
    existing = (previous or {}).get('conversation') or {}
    previous_messages = _messages(existing.get('messages', []))
    known = {_key(m) for m in previous_messages}
    old_refs = {s['capture'] for s in existing.get('snapshots', [])}
    latest = store.conn.execute('SELECT payload_json FROM boss_review_rounds WHERE source_key=? ORDER BY id DESC LIMIT 1', (source_key,)).fetchone()
    active = json.loads(latest[0]) if latest else None
    # The first HR turn can already be archived when we first observe the
    # user's answer. Carry its original evidence only until that first pairing.
    awaiting_answer = ({_key(m): m for m in previous_messages}
                       if active is None and all(m['direction'] == 'hr' for m in previous_messages) else {})
    for capture in record['conversation'].get('snapshots', []):
        if capture['capture'] in old_refs:
            continue
        loaded = _messages(capture['messages'])
        new = [m for m in loaded if _key(m) not in known]
        for message in new:
            if message['direction'] != 'hr':
                continue
            _, findings = _analysis(record, [message])
            if findings:
                version = digest([source_key, _key(message), message['text']])
                store.conn.execute('INSERT OR IGNORE INTO boss_screen_observations(source_key,snapshot_id,evidence_digest,findings_json) VALUES(?,?,?,?)',
                                   (source_key, snapshot_id, version, canonical_json(findings)))
        has_me = any(direction == 'me' for direction, _ in known) or any(m['direction'] == 'me' for m in loaded)
        known.update(_key(m) for m in new)
        if not new:
            continue
        if not has_me:
            if active is None:
                for message in new:
                    awaiting_answer.setdefault(_key(message), message)
            continue
        if capture.get('purpose') == 'before_send':
            continue
        if awaiting_answer:
            # Earlier HR messages may have scrolled out of the current window.
            # They are still attributable to this same, already scoped record.
            visible = {_key(m) for m in loaded}
            loaded = [*(m for key, m in awaiting_answer.items() if key not in visible), *loaded]
            new = [*awaiting_answer.values(), *new]
            awaiting_answer.clear()
        context, remaining = [], MAX_CONTEXT_CHARS
        for message in reversed(loaded[-MAX_CONTEXT_MESSAGES:]):
            if remaining <= 0:
                break
            text = message['text']
            if len(text) > remaining:
                continue  # The archival record still keeps all original text.
            remaining -= len(text)
            context.append(message)
        context.reverse()
        pending = []
        for message in new:
            previous_direction = (pending[-1]['direction'] if pending else (active or {}).get('last_direction'))
            if message['direction'] == 'hr' and (active is None or previous_direction == 'me'):
                if pending and active is not None:
                    active = _save_round(store, record, source_key, snapshot_id, active, pending, capture, context, loaded)
                active = {'id': digest([source_key, 'hr', _key(message)]),
                          'observed_at': message.get('observed_at', capture.get('observed_at')),
                          'capture': message.get('capture') or capture['capture'], 'new_message_ids': [], 'experiences': [], 'findings': []}
                pending = []
            if active is not None:
                pending.append(message)
        if pending:
            active = _save_round(store, record, source_key, snapshot_id, active, pending, capture, context, loaded)


def _save_round(store, record, source_key, snapshot_id, active, new, capture, context, loaded):
    # Risk and explicit unavailability are checked against every newly
    # observed original. The bounded context is only the review input window.
    experiences, findings = _analysis(record, new)
    result = {**active, 'new_message_ids': [*active['new_message_ids'], *(m['id'] for m in new)],
              'last_direction': new[-1]['direction'], 'last_observed_at': capture.get('observed_at'),
              'input_message_ids': [m['id'] for m in context], 'input_limited': len(context) < len(loaded),
              'experiences': _merge_experiences([*active['experiences'], *experiences]),
              'findings': list({digest(f): f for f in [*active['findings'], *findings]}.values())}
    version = digest([active['id'], [_key(m) for m in new]])
    store.conn.execute('INSERT OR IGNORE INTO boss_review_rounds(source_key,snapshot_id,evidence_digest,payload_json,findings_json,created_at) VALUES(?,?,?,?,?,?)',
                       (source_key, snapshot_id, version, canonical_json(result), canonical_json(findings), now_iso()))
    return result


def read_rounds(store, source_key):
    latest = {}
    for row in store.conn.execute('SELECT payload_json FROM boss_review_rounds WHERE source_key=? ORDER BY id', (source_key,)):
        episode = json.loads(row[0])
        latest[episode['id']] = episode
    return list(latest.values())
