"""候选剪辑包的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class EditBundlesTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-edit-bundle', {'code': 'CUT-A17', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-edit-bundle', {'code': 'CUT-A17'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'CUT-A17', 'curve': 'CURVE-A', 'curve_seen': 1, 'card_seen': 1, 'expected_frame': 'F-108', 'asset_seen': 1, 'station': '剪辑 B 台'}
        payload['code'] = ' bad / internal '
        self.rejected('register-edit-bundle', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-edit-bundle')['items']), 1)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-edit-bundle', {'code': 'CUT-A17', 'curve': 'CURVE-A', 'curve_seen': 1, 'card_seen': 1, 'expected_frame': 'F-108', 'asset_seen': 1, 'station': '剪辑 B 台'}, 'duplicate_code')
        history = self.call('revisions-edit-bundle', {'code': 'CUT-A17'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'CUT-A17')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-edit-bundle', {'code': 'CUT-A17', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-edit-bundle', {'code': 'CUT-A17'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-edit-bundle', {'code': 'CUT-A17', 'if_revision': 1})
        self.assertNotIn('CUT-A17', [row['code'] for row in self.call('browse-edit-bundle')['items']])
        changes = self.call('revisions-edit-bundle', {'code': 'CUT-A17'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-edit-bundle', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-edit-bundle', {'curve': 'CURVE-A'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'CUT-A17' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-edit-bundle', {'code': 'CUT-A17', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-edit-bundle', {'code': 'CUT-A17'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-edit-bundle', {'code': 'CUT-A17', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-edit-bundle', {'code': 'CUT-A17'})['revisions']), 1)

    def test_new_asset_revision_reopens_cut(self):
        self.call('revise-backup-frame', {'code':'F-108','if_revision':1,'asset':'D17B-0108-remaster.dpx'})
        self.assertEqual(self.call('resolve-edit-bundle', {'code':'CUT-A17'})['status'], 'reopen_cut')

    def test_later_window_withdrawal_hides_only_its_frame(self):
        self.call('withdraw-backup-frame', {'code':'F-112','if_revision':1})
        bundle = self.call('resolve-edit-bundle', {'code':'CUT-A17'})
        scan = self.call('scan-backup-frames', {'take':'A17'})
        self.assertEqual(bundle['asset'], 'D17B-0108.dpx')
        self.assertEqual(scan['excluded'], [])
        self.assertEqual([row['code'] for row in scan['frames']], ['F-108'])

    def test_changed_scoring_target_blocks_old_bundle(self):
        self.call('revise-ranking-curve', {'code':'CURVE-A','if_revision':1,'desired':0.68})
        rank = self.call('rank-exposure-candidates', {'code':'CURVE-A'})
        self.assertEqual(rank['curve_revision'], 2)
        self.assertEqual(self.call('resolve-edit-bundle', {'code':'CUT-A17'})['status'], 'reopen_cut')

    def test_bundle_has_editable_asset(self):
        result = self.call('resolve-edit-bundle', {'code': 'CUT-A17'})
        self.assertEqual(result['status'], 'deliver')
        self.assertEqual(result['asset'], 'D17B-0108.dpx')
