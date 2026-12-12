"""剪辑排序政策的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class RankingCurvesTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-ranking-curve', {'code': 'CURVE-A', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-ranking-curve', {'code': 'CURVE-A'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'CURVE-A', 'card': 'WARM-Q', 'desired': 0.75, 'light_weight': 3.0, 'risk_weight': 2.0, 'stride_cost': 0.1, 'max_error': 0.3}
        payload['code'] = ' bad / internal '
        self.rejected('register-ranking-curve', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-ranking-curve')['items']), 1)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-ranking-curve', {'code': 'CURVE-A', 'card': 'WARM-Q', 'desired': 0.75, 'light_weight': 3.0, 'risk_weight': 2.0, 'stride_cost': 0.1, 'max_error': 0.3}, 'duplicate_code')
        history = self.call('revisions-ranking-curve', {'code': 'CURVE-A'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'CURVE-A')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-ranking-curve', {'code': 'CURVE-A', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-ranking-curve', {'code': 'CURVE-A'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-ranking-curve', {'code': 'CURVE-A', 'if_revision': 1})
        self.assertNotIn('CURVE-A', [row['code'] for row in self.call('browse-ranking-curve')['items']])
        changes = self.call('revisions-ranking-curve', {'code': 'CURVE-A'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-ranking-curve', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-ranking-curve', {'card': 'WARM-Q'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'CURVE-A' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-ranking-curve', {'code': 'CURVE-A', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-ranking-curve', {'code': 'CURVE-A'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-ranking-curve', {'code': 'CURVE-A', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-ranking-curve', {'code': 'CURVE-A'})['revisions']), 1)

    def test_same_camera_backup_is_ranked(self):
        result = self.call('rank-exposure-candidates', {'code': 'CURVE-A'})
        self.assertEqual(result['status'], 'ranked')

    def test_replacement_without_adjacent_cut_stays_manual(self):
        result = self.call('rank-exposure-candidates', {'code': 'CURVE-A', 'target': 999})
        self.assertEqual(result['status'], 'manual_cut')
