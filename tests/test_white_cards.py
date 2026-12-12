"""亮卡测量的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class WhiteCardsTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-white-card', {'code': 'WARM-Q', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-white-card', {'code': 'WARM-Q'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'WARM-Q', 'take': 'A17', 'sensor': 'CAM-A', 'lower': 0.3, 'median': 0.5, 'upper': 0.8, 'take_seen': 1, 'witness': '第二次补光前白卡'}
        payload['code'] = ' bad / internal '
        self.rejected('register-white-card', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-white-card')['items']), 1)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-white-card', {'code': 'WARM-Q', 'take': 'A17', 'sensor': 'CAM-A', 'lower': 0.3, 'median': 0.5, 'upper': 0.8, 'take_seen': 1, 'witness': '第二次补光前白卡'}, 'duplicate_code')
        history = self.call('revisions-white-card', {'code': 'WARM-Q'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'WARM-Q')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-white-card', {'code': 'WARM-Q', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-white-card', {'code': 'WARM-Q'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-white-card', {'code': 'WARM-Q', 'if_revision': 1})
        self.assertNotIn('WARM-Q', [row['code'] for row in self.call('browse-white-card')['items']])
        changes = self.call('revisions-white-card', {'code': 'WARM-Q'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-white-card', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-white-card', {'take': 'A17'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'WARM-Q' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-white-card', {'code': 'WARM-Q', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-white-card', {'code': 'WARM-Q'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-white-card', {'code': 'WARM-Q', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-white-card', {'code': 'WARM-Q'})['revisions']), 1)

    def test_median_is_anchor(self):
        result = self.call('correct-luma', {'code': 'WARM-Q', 'luma': 0.5})
        self.assertEqual(result['corrected'], 0.5)

    def test_range_clips_glare(self):
        result = self.call('correct-luma', {'code': 'WARM-Q', 'luma': 0.91})
        self.assertEqual(result['corrected'], 1.0)
