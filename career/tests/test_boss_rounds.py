import copy
import tempfile
import unittest
from pathlib import Path

from career_ops.boss_review import register
from career_ops.store import Store
from test_store import TMP_ROOT


IDENTITY = {'company': '合成公司', 'hr': '合成联系人', 'avatar': 'https://img.bosszhipin.com/avatar/fixture.png',
            'job_title': '合成岗位', 'job_url': 'https://www.zhipin.com/job_detail/fixture-round.html'}
ACCOUNT = 'synthetic-rounds'


def observation(index, identifier, direction, text):
    capture = f'captures/{index}.json'
    message = {'id': identifier, 'direction': direction, 'text': text, 'failed': False, 'capture': capture,
               'observed_at': 1700000000 + index, 'sent_state': 'observed' if direction == 'hr' else 'observed_outgoing'}
    return {'capture': capture, 'purpose': 'manual', 'observed_at': message['observed_at'], 'identity': IDENTITY,
            'account': ACCOUNT, 'messages': [message], 'truncated': False}


def record(*captures):
    return {'schema': 'boss-company-review-v1', 'account': ACCOUNT, 'identity': IDENTITY,
            'batch_id': 'a'*24, 'item_id': 'b'*24, 'original_jd': {'job': {
                'company': IDENTITY['company'], 'title': IDENTITY['job_title'], 'url': IDENTITY['job_url'], 'description': '合成 JD'}},
            'conversation': {'messages': [message for row in captures for message in row['messages']], 'snapshots': list(captures)},
            'progress': {'status': 'observed'}}


class BossRoundTests(unittest.TestCase):
    def test_hr_first_and_later_answer_form_one_round_without_inventing_experience(self):
        first = observation(101, 'hr-first', 'hr', '您好，方便交流吗？')
        answer = observation(102, 'me-answer', 'me', '您好，可以。')
        next_hr = observation(105, 'hr-next', 'hr', '好的，稍后联系。')
        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as directory, Store(Path(directory) / 'rounds.sqlite3') as store:
            opened = register(store, record(first))
            self.assertEqual(opened['rounds'], [])
            paired = register(store, record(first, answer))
            self.assertEqual(len(paired['rounds']), 1)
            episode = paired['rounds'][0]
            self.assertEqual(episode['observed_at'], first['observed_at'])
            self.assertEqual(episode['capture'], first['capture'])
            self.assertEqual(episode['new_message_ids'], ['hr-first', 'me-answer'])
            self.assertEqual(episode['input_message_ids'], ['hr-first', 'me-answer'])
            self.assertEqual(episode['experiences'], [])

            repeated = register(store, record(first, answer))
            self.assertFalse(repeated['created'])
            self.assertEqual(repeated['rounds'], paired['rounds'])
            backfill = copy.deepcopy(record(first, answer))
            backfill['progress']['rechecked'] = True
            status_only = register(store, backfill)
            self.assertTrue(status_only['created'])
            self.assertEqual(status_only['rounds'], paired['rounds'])
            # A new capture of the same platform message preserves its logical ID.
            reread = observation(104, 'me-answer', 'me', '您好，可以。')
            self.assertEqual(register(store, record(first, answer, reread))['rounds'], paired['rounds'])

            continued = register(store, record(first, answer, reread, next_hr))['rounds']
            self.assertEqual(len(continued), 2)
            self.assertEqual(continued[0], episode)
            self.assertNotEqual(continued[1]['id'], episode['id'])
            self.assertEqual(continued[1]['new_message_ids'], ['hr-next'])


if __name__ == '__main__':
    unittest.main()
