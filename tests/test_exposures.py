"""备份实拍帧的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class ExposuresTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-backup-frame', {'code': 'F-108', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-backup-frame', {'code': 'F-108'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'F-108', 'take': 'A17', 'frame': 108, 'palette': 'paper-warm', 'luma': 0.66, 'occluded': 0.1, 'asset': 'D17B-0108.dpx'}
        payload['code'] = ' bad / internal '
        self.rejected('register-backup-frame', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-backup-frame')['items']), 2)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-backup-frame', {'code': 'F-108', 'take': 'A17', 'frame': 108, 'palette': 'paper-warm', 'luma': 0.66, 'occluded': 0.1, 'asset': 'D17B-0108.dpx'}, 'duplicate_code')
        history = self.call('revisions-backup-frame', {'code': 'F-108'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'F-108')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-backup-frame', {'code': 'F-108', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-backup-frame', {'code': 'F-108'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-backup-frame', {'code': 'F-108', 'if_revision': 1})
        self.assertNotIn('F-108', [row['code'] for row in self.call('browse-backup-frame')['items']])
        changes = self.call('revisions-backup-frame', {'code': 'F-108'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-backup-frame', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-backup-frame', {'take': 'A17'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'F-108' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-backup-frame', {'code': 'F-108', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-backup-frame', {'code': 'F-108'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-backup-frame', {'code': 'F-108', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-backup-frame', {'code': 'F-108'})['revisions']), 1)

    def test_occlusion_filters_closest(self):
        result = self.call('scan-backup-frames', {'take': 'A17'})
        self.assertEqual(result['excluded'], ['F-112'])

    def test_frame_outside_timeline(self):
        result = self.call('scan-backup-frames', {'take': 'A17', 'target': 999})
        self.assertEqual(result['status'], 'missing_backup')
