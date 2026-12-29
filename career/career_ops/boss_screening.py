"""Career-store screening decisions for an exact observed Boss subject."""
from __future__ import annotations

import json
import re
import unicodedata
from .store import StateError, digest, now_iso


JOB = re.compile(r'https://www\.zhipin\.com/job_detail/[^/?#]+\.html')
COMPANY = re.compile(r'https://www\.zhipin\.com/gongsi/[^/?#]+\.html')
SCOPES = ('company', 'job', 'hr')
VERDICTS = {'cannot_continue', 'suspected_risk', 'confirmed_risk', 'clear'}
PAYMENT = re.compile(r'(?:需要|须|先|请|必须).{0,14}(?:交|支付|转账|打款|缴纳).{0,12}(?:押金|保证金|培训费|入职费|报名费)|(?:押金|保证金|培训费|入职费).{0,10}(?:先支付|先交|扫码支付|转账)')
NEGATED = re.compile(r'无需|不用|不需要|不会|不收|不交|提醒|谨防|不要')
SECTION_NAMES = {
    '部门简介': 'team', '部门介绍': 'team', '团队简介': 'team', '团队介绍': 'team',
    '岗位职责': 'duties', '职位职责': 'duties', '工作职责': 'duties', '工作内容': 'duties',
    '任职要求': 'requirements', '任职资格': 'requirements', '岗位要求': 'requirements', '职位要求': 'requirements',
    '你的收获': 'other', '你将收获': 'other', '岗位福利': 'other', '福利待遇': 'other', '工作信息': 'other',
}
SECTION = re.compile(r'(?m)^\s*[【\[]?(' + '|'.join(SECTION_NAMES) + r')\s*(?:[】\]:：][ \t]*|(?=\n))')
NAMED_TEAM = re.compile(r'([\w\u4e00-\u9fff]{2,24}(?:项目组|中心|团队|部门|部))\s*(?:是|承担|负责|隶属|属于)')
CONCRETE_DUTY = re.compile(r'需求|原型|交互|反馈|版本|文档|代码|脚本|接口|功能|调试|上线|测试|数据|算法|部署|工艺|素材|自动化')
SCHEMA = """
CREATE INDEX IF NOT EXISTS boss_screen_job ON boss_review_snapshots(json_extract(payload_json,'$.account'),json_extract(payload_json,'$.identity.job_url'),id);
CREATE INDEX IF NOT EXISTS boss_screen_hr ON boss_review_snapshots(json_extract(payload_json,'$.account'),json_extract(payload_json,'$.identity.avatar'),id);
CREATE INDEX IF NOT EXISTS boss_screen_company ON boss_review_snapshots(json_extract(payload_json,'$.account'),json_extract(payload_json,'$.identity.company'),id);
CREATE INDEX IF NOT EXISTS boss_screen_application_url ON source_aliases(source_url,opportunity_id);
CREATE TABLE IF NOT EXISTS boss_screen_marks (
 id INTEGER PRIMARY KEY, subject_key TEXT NOT NULL, scope TEXT NOT NULL, verdict TEXT NOT NULL,
 snapshot_id INTEGER NOT NULL REFERENCES boss_review_snapshots(id), note TEXT NOT NULL, created_at TEXT NOT NULL,
 event_digest TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS boss_screen_latest ON boss_screen_marks(subject_key,id);
CREATE TABLE IF NOT EXISTS boss_screen_observations (
 id INTEGER PRIMARY KEY, source_key TEXT NOT NULL, snapshot_id INTEGER NOT NULL REFERENCES boss_review_snapshots(id),
 evidence_digest TEXT NOT NULL UNIQUE, findings_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS boss_screen_observation_source ON boss_screen_observations(source_key,id);
CREATE TRIGGER IF NOT EXISTS immutable_boss_screen_mark_update BEFORE UPDATE ON boss_screen_marks
 BEGIN SELECT RAISE(ABORT,'immutable boss screening mark'); END;
CREATE TRIGGER IF NOT EXISTS immutable_boss_screen_mark_delete BEFORE DELETE ON boss_screen_marks
 BEGIN SELECT RAISE(ABORT,'immutable boss screening mark'); END;
CREATE TRIGGER IF NOT EXISTS immutable_boss_screen_observation_update BEFORE UPDATE ON boss_screen_observations
 BEGIN SELECT RAISE(ABORT,'immutable boss screening observation'); END;
CREATE TRIGGER IF NOT EXISTS immutable_boss_screen_observation_delete BEFORE DELETE ON boss_screen_observations
 BEGIN SELECT RAISE(ABORT,'immutable boss screening observation'); END;
"""


def subject_keys(record):
    identity = record.get('identity') or {}
    account = record.get('account')
    if not isinstance(account, str) or not account.strip() or not identity.get('company'):
        return {}
    company_url = record.get('company_url')
    job_url = identity.get('job_url')
    company = company_url if isinstance(company_url, str) and COMPANY.fullmatch(company_url) else None
    job = job_url if isinstance(job_url, str) and JOB.fullmatch(job_url) else None
    keys = {}
    if company:
        keys['company'] = digest([account, company])
    if job:
        keys['job'] = digest([account, job])
    hr, avatar = identity.get('hr'), identity.get('avatar')
    # Without a stable company ID, restrict HR evidence to the exact posting.
    # A known default illustration is never used to match across postings.
    strong_avatar = avatar and not re.search(r'default|(^|/)common[/._-]|placeholder', avatar, re.I)
    hr_anchor = (company if strong_avatar else None) or job
    if hr and avatar and hr_anchor:
        keys['hr'] = digest([account, hr_anchor, hr, avatar])
    return keys


def marks(store, record):
    keys = subject_keys(record)
    history = []
    for key in keys.values():
        history.extend(dict(row) for row in store.conn.execute('''SELECT id,scope,verdict,note,created_at,snapshot_id
                                  FROM boss_screen_marks WHERE subject_key=? ORDER BY id''', (key,)))
    return sorted(history, key=lambda row: row['id'])


def put_mark(store, payload):
    if (not isinstance(payload, dict) or set(payload) != {'snapshot_id', 'scope', 'verdict', 'note'}
            or type(payload['snapshot_id']) is not int or payload['scope'] not in SCOPES or payload['verdict'] not in VERDICTS
            or not isinstance(payload['note'], str) or not 1 <= len(payload['note'].strip()) <= 1200):
        raise StateError('请选择明确的标注对象并填写依据')
    snap = store.conn.execute('SELECT payload_json FROM boss_review_snapshots WHERE id=?', (payload['snapshot_id'],)).fetchone()
    if not snap:
        raise StateError('找不到本次交流登记')
    record = json.loads(snap[0])
    key = subject_keys(record).get(payload['scope'])
    if not key:
        raise StateError('该范围缺少可核对的稳定身份，请选择能够核对的对象')
    note = payload['note'].strip()
    with store.conn:
        store.conn.execute('BEGIN IMMEDIATE')
        latest = store.conn.execute('SELECT * FROM boss_screen_marks WHERE subject_key=? ORDER BY id DESC LIMIT 1', (key,)).fetchone()
        if (latest and latest['verdict'] == payload['verdict'] and latest['note'] == note
                and latest['snapshot_id'] == payload['snapshot_id']):
            return {'ok': True, 'history': marks(store, record), 'subject_key': key}
        version = digest([key, payload, latest['id'] if latest else None])
        store.conn.execute('INSERT INTO boss_screen_marks(subject_key,scope,verdict,snapshot_id,note,created_at,event_digest) VALUES(?,?,?,?,?,?,?)',
                           (key, payload['scope'], payload['verdict'], payload['snapshot_id'], note, now_iso(), version))
    return {'ok': True, 'history': marks(store, record), 'subject_key': key}


def affirmative_clauses(text):
    return [clause for clause in re.split(r'[。；\n]|[，,]\s*(?:但是|但|不过)', text) if not NEGATED.search(clause)]


def _jd_scope(known, job_url):
    return (job_url and isinstance(known, dict) and known.get('job_url') == job_url
            and isinstance(known.get('description'), str) and 0 < len(known['description']) <= 40000)


def _archived_jd(record):
    raw = record.get('original_jd') or {}
    job = raw.get('job') or {}
    return {'job_url': job.get('url'), 'description': job.get('description'),
            'capture': raw.get('capture'), 'observed_at': raw.get('read_at') or job.get('captured_at')}


def _jd_payment_evidence(basis):
    segments = re.split(r'[，,／/]\s*(?=谨防诈骗|请勿|(?:本)?公司不收)', basis['description'])
    for segment in segments:
        for clause in affirmative_clauses(segment):
            payment = PAYMENT.search(clause)
            if payment and not re.search(r'请勿|严禁|禁止|防范诈骗', clause):
                # Keep a verbatim source clause while bounding the decision output.
                yield {'source': 'job', 'quote': clause.strip() if len(clause) <= 360 else payment.group(),
                       'capture': basis.get('capture'), 'observed_at': basis.get('observed_at')}


def _compact(value):
    return ''.join(char for char in value.casefold() if char.isalnum())


def _section_clauses(value):
    # Detail views and list views serialize the same numbered bullets differently.
    cleaned = re.sub(r'(?m)^\s*\d+\s*[.、)]\s*', '', value)
    clauses = (clause.strip() for clause in re.split(r'[。\r\n；;]', cleaned))
    return {key: clause for clause in clauses if len(key := _compact(clause)) >= 16}


def _repost_profile(basis):
    text = unicodedata.normalize('NFKC', basis['description'])
    headings = list(SECTION.finditer(text))
    blocks = {}
    for index, header in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        blocks.setdefault(SECTION_NAMES[header[1]], text[header.end():end].strip())
    team = blocks.get('team', '')
    names = {m[1] for m in NAMED_TEAM.finditer(team)} - {'我们团队', '本团队', '该团队', '公司团队', '本部门', '该部门', '公司部门'}
    if len(_compact(team)) < 80 or not names:
        return None
    duties, requirements = (_section_clauses(blocks.get(field, '')) for field in ('duties', 'requirements'))
    if len(duties) < 4 or len(requirements) < 3:
        return None
    return {'team': _compact(team), 'named_team': names, 'duties': duties, 'requirements': requirements}


def _repost_overlap(current, previous):
    if not previous or current['team'] != previous['team'] or not current['named_team'].intersection(previous['named_team']):
        return None
    duties = current['duties'].keys() & previous['duties'].keys()
    requirements = current['requirements'].keys() & previous['requirements'].keys()
    if (len(duties) < 4 or len(requirements) < 3
            or sum(len(key) for key in duties) < 100
            or sum(bool(CONCRETE_DUTY.search(key)) for key in duties) < 3
            or 5 * len(duties) < 4 * max(len(current['duties']), len(previous['duties']))
            or 5 * len(requirements) < 4 * max(len(current['requirements']), len(previous['requirements']))):
        return None
    return len(duties), len(requirements), next(clause for key, clause in current['duties'].items() if key in duties)


def _possible_repost(store, target, basis):
    company = target.get('company_url')
    if (not isinstance(company, str) or not COMPANY.fullmatch(company) or not basis or target.get('followup')):
        return None
    current = _repost_profile(basis)
    if not current:
        return None
    job = target['identity'].get('job_url')
    records = store.conn.execute('''SELECT b.id,b.payload_json,
          (SELECT a.id FROM applications a WHERE a.opportunity_id=b.opportunity_id LIMIT 1) AS application_id
          FROM boss_review_snapshots b WHERE b.id IN (
            SELECT max(id) FROM boss_review_snapshots WHERE json_extract(payload_json,'$.account')=?
              AND json_extract(payload_json,'$.identity.company')=? AND json_extract(payload_json,'$.company_url')=?
              AND json_extract(payload_json,'$.identity.job_url')<>? GROUP BY source_key) ORDER BY b.id DESC''',
          (target['account'], target['identity']['company'], company, job))
    for saved in records:
        record = json.loads(saved['payload_json'])
        receipt = next((m for m in record['conversation']['messages'] if m.get('direction') == 'me'
                        and m.get('sent_state') == 'receipt_confirmed' and m.get('confirmed_at') and not m.get('failed')), None)
        if not saved['application_id'] and (record['progress'].get('status') != 'sent' or not receipt):
            continue
        prior = _archived_jd(record)
        if not _jd_scope(prior, record['identity'].get('job_url')):
            continue
        shared = _repost_overlap(current, _repost_profile(prior))
        if not shared:
            continue
        duties, requirements, quote = shared
        linked = {'source': 'application', 'id': saved['application_id']} if saved['application_id'] else {
            'source': 'conversation', 'id': receipt['id'], 'capture': receipt.get('capture'), 'observed_at': receipt['confirmed_at']}
        return {'severity': 'hold', 'code': 'possible_reposted_opportunity', 'scope': 'job',
                'message': f'同公司另一岗位已有投递或完整联系回执，团队介绍及 {duties} 项职责、{requirements} 项任职要求相同。核对是否为同一招聘机会后再联系。',
                'evidence': [{'source': 'job', 'id': saved['id'], 'capture': prior.get('capture'),
                              'job_url': record['identity']['job_url']},
                             {'source': 'job', 'capture': basis.get('capture'), 'quote': quote}, linked]}
    return None


def check(store, target):
    if not isinstance(target, dict) or not isinstance(target.get('identity'), dict) or not subject_keys(target):
        raise StateError('缺少可核对的 BOSS 账号或岗位身份')
    account, identity = target['account'], target['identity']
    keys = subject_keys(target)
    job = identity.get('job_url')
    live_jd = target.get('jd')
    jd_basis = live_jd if _jd_scope(live_jd, job) else None
    scope_marks = {mark['scope']: mark for mark in marks(store, target)}
    findings = []

    def finding(severity, code, scope, message, evidence):
        findings.append({'severity': severity, 'code': code, 'scope': scope, 'message': message, 'evidence': evidence})

    for scope, mark in scope_marks.items():
        verdict = mark['verdict']
        if verdict == 'clear':
            continue
        label = {'cannot_continue': '本人已确认此范围无法推进', 'suspected_risk': '本人标注疑似风险，需先核实',
                 'confirmed_risk': '本人已确认此范围有风险'}[verdict]
        finding('hold' if verdict == 'suspected_risk' else 'block', verdict, scope, label,
                [{'source': 'user_mark', 'id': mark['id'], 'quote': mark['note'], 'observed_at': mark['created_at']}])

    applications = store.conn.execute('''SELECT DISTINCT a.id,a.opportunity_id,a.sent_at,o.company,o.role_title,
             EXISTS(SELECT 1 FROM source_aliases x WHERE x.opportunity_id=o.id AND
                    (x.source_url=? OR (x.identity_kind='official_url' AND x.identity_value=?))
                    AND (x.source_channel NOT LIKE 'boss:%' OR x.source_channel=?)) AS same_job
             FROM applications a JOIN opportunities o ON o.id=a.opportunity_id
             WHERE (o.company=? AND o.role_title=?) OR
                EXISTS(SELECT 1 FROM source_aliases x WHERE x.opportunity_id=o.id AND
                    (x.source_url=? OR (x.identity_kind='official_url' AND x.identity_value=?)))''',
             (job, job, 'boss:' + digest(account), identity['company'], identity.get('job_title'), job, job)).fetchall()
    for row in (() if target.get('followup') else applications):
        if row['same_job'] and job:
            finding('block', 'applied_same_job', 'job', '已有主项目实际投递回执，跳过同一岗位',
                    [{'source': 'application', 'id': row['id'], 'observed_at': row['sent_at']}])
        elif row['company'] == identity['company'] and row['role_title'] == identity.get('job_title'):
            finding('hold', 'possible_same_application', 'unverified', '主项目有同名公司和职位的已投记录，需核对是否同岗',
                    [{'source': 'application', 'id': row['id'], 'observed_at': row['sent_at']}])

    records = store.conn.execute('''SELECT b.id,b.source_key,b.payload_json FROM boss_review_snapshots b WHERE b.id IN (
          SELECT max(id) FROM boss_review_snapshots WHERE json_extract(payload_json,'$.account')=? AND
          (json_extract(payload_json,'$.identity.job_url')=? OR json_extract(payload_json,'$.identity.avatar')=?) GROUP BY source_key)
          ORDER BY b.id DESC''', (account, job, identity.get('avatar')))
    contacted = set()
    for snapshot in records:
        record = json.loads(snapshot['payload_json'])
        prior_keys = subject_keys(record)
        same = [scope for scope in ('hr', 'job') if scope in keys and keys[scope] == prior_keys.get(scope)]
        if not same:
            continue
        if jd_basis is None and 'job' in same:
            archived = _archived_jd(record)
            if _jd_scope(archived, job):
                jd_basis = archived
        conversation = record['conversation']['messages']
        own_messages = [m for m in conversation if m.get('direction') == 'me' and not m.get('failed')]
        latest = own_messages[-1] if own_messages else None
        same_record = target.get('exclude') == [record['batch_id'], record['item_id']]
        if not target.get('continuation') and not same_record and latest and same[0] not in contacted:
            contacted.add(same[0])
            finding('block', 'contacted', same[0], '已有此范围的本人发言记录，避免重复首次联系',
                    [_message_evidence(latest)])
        for episode in store.conn.execute('SELECT snapshot_id,findings_json FROM boss_screen_observations WHERE source_key=?', (snapshot['source_key'],)):
            if 'job' not in same:
                continue
            for observed in json.loads(episode['findings_json']):
                matched_scope = observed['scope']
                if matched_scope not in same:
                    continue
                current = scope_marks.get(matched_scope) or scope_marks.get('job')
                if current and current['snapshot_id'] >= episode['snapshot_id']:
                    continue
                finding(observed['severity'], observed['code'], matched_scope, observed['message'], observed['evidence'])
    if jd_basis is not None:
        evidence = list({row['quote']: row for row in _jd_payment_evidence(jd_basis)}.values())
        if evidence:
            finding('hold', 'suspected_jd_payment', 'job', 'JD 原文要求申请人缴费，先核实费用和岗位身份', evidence)
    if repost := _possible_repost(store, target, jd_basis):
        findings.append(repost)
    unlinked = store.conn.execute('''SELECT id FROM boss_review_snapshots WHERE json_extract(payload_json,'$.account')=?
        AND json_extract(payload_json,'$.identity.company')=? AND json_extract(payload_json,'$.identity.job_url') IS NULL
        ORDER BY id DESC LIMIT 1''', (account, identity['company'])).fetchone()
    if unlinked:
        finding('info', 'unlinked_company_history', 'unverified', '本地有同名公司交流，缺岗位链接，需手工核对身份',
                [{'source': 'conversation', 'id': unlinked['id']}])
    ordered = sorted({digest(row): row for row in findings}.values(), key=lambda row: {'block': 0, 'hold': 1, 'info': 2}[row['severity']])
    status = ordered[0]['severity'] if ordered and ordered[0]['severity'] != 'info' else 'allow'
    return {'status': status, 'message': ordered[0]['message'] if ordered else '未见本地已投、重复联系或风险记录', 'findings': ordered}


def _message_evidence(message):
    return {'source': 'conversation', 'id': message.get('id'), 'quote': message.get('text'),
            'capture': message.get('capture'), 'observed_at': message.get('observed_at')}
