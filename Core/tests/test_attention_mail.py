"""同一组真实收件，从文件工位迁入收件库，核对未办与办结读数。"""
import unittest
from unittest.mock import patch

import test_headless as local
import paos_mail
from paos_attention_service import (
    handle_mail_input, list_project_mail_inputs, read_home_state, read_project_mail_input,
)
from paos_inbox_migrate import migrate


class AttentionTests(unittest.TestCase):
    def setUp(self):
        fixture = local.HeadlessTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture

    def test_mail_and_home_agree_before_and_after_migration(self):
        fixture = self.fixture
        who = ('3002', '3002-s002')
        home = fixture.vault / 'Workstations' / who[1]
        args = dict(root=fixture.vault, agent_id=who[1],
                    project=local.ProjectRegistry(fixture.install).read(who[0]))
        for mid in ('unread', 'seen', 'resolved', 'done'):
            fixture.send(mid, '--silent')
            notice = read_project_mail_input(**args, message_id=mid)['notice']
            if mid in ('seen', 'done'):
                fixture.call('attention', 'read', *who, notice['notice_id'])
            if mid in ('resolved', 'done'):
                fixture.call('attention', 'handle', *who, notice['notice_id'],
                             '--resolution', '已核', '--action-ref', 'Works/result.md')
        (home / 'mailbox' / 'old.md').write_text('---\nmessage_id: old\n---\n未配对的旧信', encoding='utf8')
        # 旧标记与新通知故意相反，避免两套状态碰巧相同而漏测。
        paos_mail.mark_mail_handled(fixture.vault, who[1], 'seen', reason='旧记录')
        for store in ('files', 'database'):
            with self.subTest(store=store):
                if store == 'database':
                    migrate(home, fixture.data / 'recipient.sqlite3', 'apply')
                with patch.object(paos_mail, 'read_handling', wraps=paos_mail.read_handling) as legacy:
                    listing = list_project_mail_inputs(**args)
                    read = read_project_mail_input(**args, message_id='resolved')
                    legacy.assert_not_called()
                self.assertEqual((listing['pending_count'], listing['unmapped_count'],
                                  listing['unresolved_count']), (2, 1, 3))
                self.assertEqual({r['message_id']: r['input_state'] for r in listing['items']},
                                 dict(unread='pending', seen='pending', resolved='handled',
                                      done='handled', old='unmapped'))
                self.assertEqual(read['mail']['handling']['reason'], '已核')
                recovery = read_home_state(listing['home'])['read_model']['recovery']
                expected = dict(unread_pending='unread', read_pending='seen', handled_unread='resolved')
                self.assertEqual(recovery['counts'], dict.fromkeys(expected, 1))
                for key, mid in expected.items():
                    self.assertEqual([row['source_ref'] for row in recovery[key]], [mid])
                old = paos_mail.list_mail(fixture.vault, who[1])
                self.assertEqual(old['unhandled_count'], 4)
                self.assertEqual([(r['message_id'], r['handling_reason'])
                                  for r in old['items'] if r['handled']], [('seen', '旧记录')])

    def test_handle_stops_at_match_and_preserves_unreadable_row(self):
        f = self.fixture
        who = '3002-s002'
        args = dict(root=f.vault, agent_id=who, project=local.ProjectRegistry(f.install).read('3002'))
        f.send('z-first', '--silent')
        damaged = f.vault / 'Workstations' / who / 'mailbox' / 'a-last.md'
        damaged.write_bytes(b'\xff')
        with patch.object(paos_mail.inbox, 'text', wraps=paos_mail.inbox.text) as reads:
            result = handle_mail_input(**args, message_id='z-first', resolution='已核',
                                       action_ref='Works/result.md')
            self.assertNotIn(damaged, [call.args[0] for call in reads.call_args_list])
        self.assertEqual(result['notice']['state'], 'handled')
        old = paos_mail.list_mail(f.vault, who)['items'][-1]
        new = list_project_mail_inputs(**args)['items'][-1]
        self.assertEqual(old['handling_state'], 'unhandled')
        self.assertEqual(new['input_state'], 'unmapped')
        self.assertEqual(new['error'], old['error'])
        self.assertNotIn('handling_state', new)
