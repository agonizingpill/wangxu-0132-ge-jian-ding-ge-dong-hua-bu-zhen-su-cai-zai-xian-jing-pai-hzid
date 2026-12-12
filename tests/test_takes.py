"""镜头范围的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class TakesTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-take', {'code': 'A17', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-take', {'code': 'A17'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'A17', 'camera': 'CAM-A', 'start_frame': 100, 'end_frame': 127, 'requested': 112, 'palette': 'paper-warm', 'beat': 4}
        payload['code'] = ' bad / internal '
        self.rejected('register-take', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-take')['items']), 1)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-take', {'code': 'A17', 'camera': 'CAM-A', 'start_frame': 100, 'end_frame': 127, 'requested': 112, 'palette': 'paper-warm', 'beat': 4}, 'duplicate_code')
        history = self.call('revisions-take', {'code': 'A17'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'A17')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-take', {'code': 'A17', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-take', {'code': 'A17'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-take', {'code': 'A17', 'if_revision': 1})
        self.assertNotIn('A17', [row['code'] for row in self.call('browse-take')['items']])
        changes = self.call('revisions-take', {'code': 'A17'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-take', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-take', {'camera': 'CAM-A'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'A17' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-take', {'code': 'A17', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-take', {'code': 'A17'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-take', {'code': 'A17', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-take', {'code': 'A17'})['revisions']), 1)

    def test_beat_window(self):
        result = self.call('replacement-neighborhood', {'code': 'A17'})
        self.assertEqual(result['frames'], [112, 108, 116, 104, 120])

    def test_seam_is_hard(self):
        result = self.call('replacement-neighborhood', {'code': 'A17', 'target': 130})
        self.assertEqual(result['frames'], [])
