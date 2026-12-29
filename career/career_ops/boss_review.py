"""私有 BOSS 交流登记。原采集快照不覆盖，首次联系不冒充正式投递。"""
from __future__ import annotations
import json
import re
from datetime import datetime, timezone
from .store import StateError, canonical_json, digest, now_iso
from . import boss_rounds, boss_screening

SCHEMA = """
CREATE TABLE IF NOT EXISTS boss_review_snapshots (
 id INTEGER PRIMARY KEY, opportunity_id INTEGER NOT NULL REFERENCES opportunities(id),
 contact_id INTEGER NOT NULL REFERENCES contacts(id), source_key TEXT NOT NULL,
 snapshot_digest TEXT NOT NULL UNIQUE, payload_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS boss_review_source ON boss_review_snapshots(source_key,id);
CREATE TRIGGER IF NOT EXISTS immutable_boss_review_update BEFORE UPDATE ON boss_review_snapshots
 BEGIN SELECT RAISE(ABORT,'immutable boss review'); END;
CREATE TRIGGER IF NOT EXISTS immutable_boss_review_delete BEFORE DELETE ON boss_review_snapshots
 BEGIN SELECT RAISE(ABORT,'immutable boss review'); END;
""" + boss_rounds.SCHEMA + boss_screening.SCHEMA


def register(store, record: dict) -> dict:
    """Accept one existing plugin record; no network, candidate facts or send authority."""
    if not isinstance(record, dict) or record.get('schema') != 'boss-company-review-v1':
        raise StateError('BOSS 登记格式无效')
    identity, jd = record.get('identity') or {}, record.get('original_jd') or {}
    account = record.get('account')
    if (not isinstance(identity, dict) or not isinstance(jd, dict) or not isinstance(account, str) or not account.strip()
            or any(not isinstance(identity.get(k), str) or not identity[k].strip()
                   for k in ('company', 'job_title', 'hr', 'avatar'))
            or (identity.get('job_url') is not None and not re.fullmatch(r'https://www\.zhipin\.com/job_detail/[^/?#]+\.html', identity['job_url']))
            or any(not re.fullmatch(r'[a-f0-9]{24}', record.get(k) or '') for k in ('batch_id', 'item_id'))):
        raise StateError('BOSS 账号、公司、职位或HR身份不完整，不能跨档登记')
    job = jd.get('job') or {}
    if any(job.get(jk) and job[jk] != identity[ik] for jk, ik in
           (('company', 'company'), ('title', 'job_title'), ('url', 'job_url'))):
        raise StateError('原 JD 与交流身份不一致')
    conversation = record.get('conversation') or {}
    if not isinstance(conversation, dict) or not isinstance(conversation.get('messages'), list):
        raise StateError('缺少明确的对话采集范围')
    for snapshot in conversation.get('snapshots', []):
        if snapshot.get('account') != account or snapshot.get('identity') != identity:
            raise StateError('对话快照账号或对象与登记不一致')
    scope = digest([account, identity['company'], identity.get('job_url') or
                    [identity['hr'], identity['avatar'], record['batch_id'], record['item_id']], identity['job_title']])
    source_key = digest([account, *[identity[k] for k in ('company', 'job_title', 'hr', 'avatar')], record['batch_id'], record['item_id']])
    fingerprint = digest(record)
    # A scoped channel prevents source_url aliases merging different accounts.
    observation = {'company': identity['company'], 'role_title': identity['job_title'],
        'location': job.get('location') or 'unknown', 'jd_raw': job.get('description') or '',
        'source_channel': 'boss:' + digest(account), 'external_id': scope,
        'source_url': identity.get('job_url'), 'verification_status': 'unknown',
        'boss_capture': {'source': 'boss', 'jd_sha256': jd.get('hash')},
        'observed_at': _observed_time(jd.get('read_at') or job.get('captured_at')) or 'unknown'}
    with store.conn:
        store.conn.execute('BEGIN IMMEDIATE')
        seen = store.conn.execute('SELECT id,opportunity_id,contact_id FROM boss_review_snapshots WHERE snapshot_digest=?', (fingerprint,)).fetchone()
        if seen:
            return {'ok': True, 'created': False, **dict(seen), **_review_state(store, record, source_key)}
        prior = store.conn.execute('SELECT opportunity_id,payload_json FROM boss_review_snapshots WHERE source_key=? ORDER BY id DESC LIMIT 1', (source_key,)).fetchone()
        previous = None
        if prior:
            previous = json.loads(prior['payload_json'])
            previous_url = previous['identity'].get('job_url')
            if previous_url and identity.get('job_url') and previous_url != identity['job_url']:
                raise StateError('同一问询后来给出了不同岗位链接，暂不并档')
            alias = store.conn.execute('SELECT external_id,source_url FROM source_aliases WHERE opportunity_id=? AND identity_kind=? AND source_channel=? ORDER BY id LIMIT 1',
                                       (prior['opportunity_id'], 'platform_id', observation['source_channel'])).fetchone()
            observation['external_id'], observation['source_url'] = alias['external_id'], alias['source_url']
        opportunity_id = store.ingest_observation(observation, manage_transaction=False)['opportunity_id']
        values = (opportunity_id, identity['hr'], 'hr', 'boss', digest([account, identity['avatar']]))
        store.conn.execute('INSERT OR IGNORE INTO contacts(opportunity_id,name,role,channel,address,created_at) VALUES(?,?,?,?,?,?)', (*values, now_iso()))
        contact_id = store.conn.execute('SELECT id FROM contacts WHERE opportunity_id=? AND name=? AND role=? AND channel=? AND address=?', values).fetchone()[0]
        store.conn.execute('INSERT OR IGNORE INTO boss_review_snapshots(opportunity_id,contact_id,source_key,snapshot_digest,payload_json,created_at) VALUES(?,?,?,?,?,?)',
                           (opportunity_id, contact_id, source_key, fingerprint, canonical_json(record), now_iso()))
        snapshot_id = store.conn.execute('SELECT id FROM boss_review_snapshots WHERE snapshot_digest=?', (fingerprint,)).fetchone()[0]
        store._event(opportunity_id, 'boss_exchange_observed', {'snapshot_id': snapshot_id, 'contact_id': contact_id,
            'source_key': source_key, 'status': (record.get('progress') or {}).get('status')}, key='boss-review:' + fingerprint)
        for message in conversation['messages']:
            _interaction(store, opportunity_id, contact_id, message)
        boss_rounds.register_rounds(store, record, previous, source_key, snapshot_id)
    return {'ok': True, 'created': True, 'id': snapshot_id, 'opportunity_id': opportunity_id,
            'contact_id': contact_id, **_review_state(store, record, source_key)}


def _review_state(store, record, source_key):
    keys = boss_screening.subject_keys(record)
    return {'source_key': source_key, 'rounds': boss_rounds.read_rounds(store, source_key),
            'risk_scopes': list(keys), 'risk_keys': keys,
            'risk_marks': boss_screening.marks(store, record)}


def _observed_time(value):
    try:
        if type(value) in (int, float):
            return datetime.fromtimestamp(value, timezone.utc).isoformat()
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
            return parsed.isoformat() if parsed.tzinfo else None
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _interaction(store, opportunity_id, contact_id, message):
    direction = message.get('direction')
    if direction not in ('me', 'hr') or message.get('failed') or not message.get('text', '').strip():
        return
    occurred = _observed_time(message.get('confirmed_at') or message.get('observed_at'))
    if not occurred:
        return  # Original fragment remains in the immutable snapshot.
    key = digest(['boss', contact_id, message.get('same_message_as', message['id']), direction, message['text']])
    store.conn.execute('''INSERT OR IGNORE INTO interactions(opportunity_id,application_id,contact_id,interaction_type,
                       content,occurred_at,interaction_digest,created_at) VALUES(?,NULL,?,?,?,?,?,?)''',
                       (opportunity_id, contact_id, 'hr_reply' if direction == 'hr' else 'note', message['text'], occurred, key, now_iso()))
    interaction = store.conn.execute('SELECT id FROM interactions WHERE interaction_digest=?', (key,)).fetchone()[0]
    store._event(opportunity_id, 'boss_message_observed', {'interaction_id': interaction, 'direction': direction,
                 'capture': message.get('capture'), 'time_kind': 'receipt_confirmed' if message.get('confirmed_at') else 'observed_at'},
                 key=f'boss-interaction:{interaction}', occurred_at=occurred)


def read(store, *, opportunity_id=None, company=None) -> list[dict]:
    """Latest per contact/source with every immutable source version still readable."""
    sql = 'SELECT b.*,o.company,o.role_title FROM boss_review_snapshots b JOIN opportunities o ON o.id=b.opportunity_id'
    clauses, args = [], []
    if opportunity_id is not None:
        clauses.append('b.opportunity_id=?'); args.append(opportunity_id)
    if company is not None:
        clauses.append('o.company=?'); args.append(company)
    if clauses:
        sql += ' WHERE ' + ' AND '.join(clauses)
    grouped = {}
    for row in store.conn.execute(sql + ' ORDER BY b.id', args):
        value = dict(row)
        value['record'] = json.loads(value.pop('payload_json'))
        versions = grouped.get(value['source_key'], {}).get('versions', [])
        grouped[value['source_key']] = {**value, 'versions': [*versions, {
            'id': value['id'], 'snapshot_digest': value['snapshot_digest'], 'record': value['record']}]}
    return [{**row, **_review_state(store, row['record'], row['source_key'])} for row in grouped.values()]


def overview(store, *, company=None, opportunity_id=None):
    companies = {}
    for row in read(store, company=company, opportunity_id=opportunity_id):
        company = companies.setdefault(row['company'], {})
        job = company.setdefault(row['opportunity_id'], {'opportunity_id': row['opportunity_id'], 'position': row['role_title'], 'hrs': {}})
        hr = job['hrs'].setdefault(row['contact_id'], {'contact_id': row['contact_id'], 'name': row['record']['identity']['hr'], 'exchanges': []})
        hr['exchanges'].append(row)
    return [{'company': name, 'positions': [{**job, 'hrs': list(job['hrs'].values())} for job in jobs.values()]}
            for name, jobs in companies.items()]
