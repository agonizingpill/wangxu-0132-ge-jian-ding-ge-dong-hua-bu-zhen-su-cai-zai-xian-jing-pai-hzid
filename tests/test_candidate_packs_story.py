"""候选包故事验收：六格去重、双剪辑首签锚定、打开流水不影响选片、
按包号回读、中断恢复幂等、晚到白卡更正的新旧快照隔离，以及纯函数性能。"""
import time

from runtime.storage import connect
from domain import candidate_packs as cp
from tests.setup_case import Scenario

SHOT = 'STORY-JUMP'
CARD = 'CARD-STORY'
CURVE = 'CURVE-STORY'
ACT_SIGN = 'F-ACT-SIGN'
FACE_SIGN = 'F-FACE-SIGN'
DECOY = 'F-OPEN-101'
DUP_1 = 'F-DUP-1'
DUP_2 = 'F-DUP-2'

# (code, frame, luma, occluded, asset)
WORLD = [
    (ACT_SIGN, 32, 0.65, 0.08, 'ACT-SIGN.dpx'),
    (FACE_SIGN, 20, 0.60, 0.02, 'FACE-SIGN.dpx'),
    (DECOY, 56, 0.95, 0.50, 'OPEN-101.dpx'),
    (DUP_1, 28, 0.62, 0.12, 'DUP-MASTER.dpx'),
    (DUP_2, 28, 0.62, 0.12, 'DUP-MASTER.dpx'),
    ('F-36', 36, 0.67, 0.10, 'F36.dpx'),
    ('F-24', 24, 0.64, 0.06, 'F24.dpx'),
    ('F-40', 40, 0.66, 0.07, 'F40.dpx'),
    ('F-16', 16, 0.58, 0.04, 'F16.dpx'),
    ('F-44', 44, 0.68, 0.15, 'F44.dpx'),
    ('F-12', 12, 0.56, 0.09, 'F12.dpx'),
    ('F-48', 48, 0.70, 0.18, 'F48.dpx'),
    ('F-08', 8, 0.54, 0.11, 'F08.dpx'),
    ('F-52', 52, 0.72, 0.22, 'F52.dpx'),
    ('F-04', 4, 0.52, 0.14, 'F04.dpx'),
    ('F-60', 60, 0.74, 0.25, 'F60.dpx'),
    ('F-00', 0, 0.50, 0.20, 'F00.dpx'),
    ('F-BAD', 34, 0.31, 0.01, 'BAD-CAL.dpx'),
]


class CandidatePackStoryTests(Scenario):
    def build_world(self, shot=SHOT, card=CARD, curve=CURVE, frames=WORLD):
        self.call('register-take', {
            'code': shot, 'camera': 'CAM-D', 'start_frame': 0, 'end_frame': 63,
            'requested': 32, 'palette': 'paper-warm', 'beat': 4,
        }, 'operator')
        self.call('register-white-card', {
            'code': card, 'take': shot, 'sensor': 'CAM-D',
            'lower': 0.30, 'median': 0.50, 'upper': 0.80,
            'take_seen': 1, 'witness': '起跳拍前白卡',
        }, 'operator')
        self.call('register-ranking-curve', {
            'code': curve, 'card': card, 'desired': 0.75,
            'light_weight': 3.0, 'risk_weight': 2.0, 'stride_cost': 0.1,
            'max_error': 0.30,
        }, 'operator')
        for code, frame, luma, occluded, asset in frames:
            self.call('register-backup-frame', {
                'code': code, 'take': shot, 'frame': frame,
                'palette': 'paper-warm', 'luma': luma, 'occluded': occluded,
                'asset': asset,
            }, 'operator')

    def sign_both(self, shot=SHOT, action=ACT_SIGN, face=FACE_SIGN):
        self.call('sign-editor-first', {'take': shot, 'editor': 'action',
                                         'frame_code': action,
                                         'witness': '动作剪辑首签'}, 'operator')
        self.call('sign-editor-first', {'take': shot, 'editor': 'face',
                                         'frame_code': face,
                                         'witness': '脸面剪辑首签'}, 'operator')

    def test_six_slots_dedupe_assets_and_readback_matches(self):
        self.build_world()
        self.sign_both()
        pack = self.call('generate-candidate-pack', {
            'code': 'PACK-BAL-1', 'take': SHOT, 'target': 32}, 'viewer')
        self.assertEqual(pack['status'], 'ready')
        self.assertEqual(len(pack['frames']), 6)
        self.assertEqual([f['position'] for f in pack['frames']], [1, 2, 3, 4, 5, 6])
        self.assertEqual(len({f['asset'] for f in pack['frames']}), 6)
        # 六格都来自该镜头的登记替帧。
        with connect(self.path) as conn:
            for frame in pack['frames']:
                row = conn.execute('SELECT take FROM exposures WHERE code=?',
                                   (frame['frame_code'],)).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row['take'], SHOT)
        # 重复登记的同一原始素材只占一个候选位，并保留两个登记号。
        dup = next(f for f in pack['frames'] if f['asset'] == 'DUP-MASTER.dpx')
        self.assertEqual(dup['registration_count'], 2)
        self.assertEqual(dup['registration_codes'], [DUP_1, DUP_2])
        # 校准失准格不进包。
        self.assertNotIn('F-BAD', pack['order'])
        # 两格首签都在六格之内。
        self.assertIn('ACT-SIGN.dpx', pack['assets'])
        self.assertIn('FACE-SIGN.dpx', pack['assets'])
        # 按包号回读得到同一结果与先后。
        readback = self.call('get-candidate-pack', {'pack_no': 'PACK-BAL-1'}, 'viewer')
        self.assertEqual(readback['order'], pack['order'])
        self.assertEqual(readback, pack)
        page = self.call('browse-candidate-packs', {'take': SHOT}, 'viewer')
        self.assertIn('PACK-BAL-1', [i['code'] for i in page['items']])

    def test_action_pack_orders_by_beat_and_leads_with_action_first_sign(self):
        self.build_world()
        self.sign_both()
        pack = self.call('generate-candidate-pack', {
            'code': 'PACK-ACTION-1', 'take': SHOT, 'target': 32,
            'editor': '动作剪辑'}, 'operator')
        self.assertEqual(pack['editor'], 'action')
        self.assertEqual(pack['frames'][0]['frame_code'], ACT_SIGN)
        distances = [f['scores']['beat_distance'] for f in pack['frames']]
        self.assertEqual(distances, sorted(distances))
        self.assertEqual(pack['anchor_positions']['action'], 1)
        self.assertIn(FACE_SIGN, pack['order'])
        # 动作视角的 lens_orders 首格同样是动作首签。
        self.assertEqual(pack['lens_orders']['action']['order'][0], ACT_SIGN)
        # 101 次打开的常看格在动作序里足够靠后，未挤掉两格首签。
        self.assertNotIn(DECOY, pack['order'])

    def test_face_pack_orders_by_occlusion_and_leads_with_face_first_sign(self):
        self.build_world()
        self.sign_both()
        pack = self.call('generate-candidate-pack', {
            'code': 'PACK-FACE-1', 'take': SHOT, 'target': 32,
            'purpose': '脸面遮挡'}, 'operator')
        self.assertEqual(pack['editor'], 'face')
        self.assertEqual(pack['frames'][0]['frame_code'], FACE_SIGN)
        occlusions = [f['occluded'] for f in pack['frames']]
        self.assertEqual(occlusions, sorted(occlusions))
        self.assertEqual(pack['anchor_positions']['face'], 1)
        self.assertIn(ACT_SIGN, pack['order'])
        self.assertEqual(pack['lens_orders']['face']['order'][0], FACE_SIGN)
        self.assertNotIn(DECOY, pack['order'])

    def test_101_opens_reorders_and_incomplete_signs_do_not_move_first_signs(self):
        self.build_world()
        self.sign_both()
        before = self.call('generate-candidate-pack', {
            'code': 'PACK-NOISE-0', 'take': SHOT, 'target': 32})
        last = None
        for _ in range(101):
            last = self.call('record-frame-open',
                             {'take': SHOT, 'frame_code': DECOY}, 'viewer')
        self.assertEqual(last['open_count'], 101)
        stats = self.call('frame-open-stats', {'take': SHOT}, 'viewer')
        decoy_group = next(g for g in stats['items'] if g['frame_code'] == DECOY)
        self.assertEqual(decoy_group['opens'], 101)
        self.assertEqual(stats['take_open_count'], 101)
        # 换序记录与未签完的包内签批持续增长。
        self.call('record-candidate-reorder',
                  {'take': SHOT, 'order': [DECOY, ACT_SIGN, FACE_SIGN]}, 'operator')
        self.call('sign-candidate-item',
                  {'take': SHOT, 'pack_code': 'PACK-NOISE-0', 'position': 3,
                   'frame_code': FACE_SIGN}, 'operator')
        # 对动作剪辑尝试把首签改成另一格：首签依据不变。
        attempt = self.call('sign-editor-first',
                            {'take': SHOT, 'editor': 'action', 'frame_code': 'F-16'},
                            'operator')
        self.assertTrue(attempt['already_signed'])
        self.assertFalse(attempt['changed'])
        self.assertTrue(attempt['conflicting_attempt'])
        signs = self.call('get-editor-first-signs', {'take': SHOT}, 'viewer')
        self.assertEqual(signs['signs']['action']['frame_code'], ACT_SIGN)
        self.assertEqual(signs['signs']['face']['frame_code'], FACE_SIGN)
        # 噪声之后重新生成，六格与先后和噪声前完全一致。
        after = self.call('generate-candidate-pack', {
            'code': 'PACK-NOISE-1', 'take': SHOT, 'target': 32})
        self.assertEqual(after['order'], before['order'])
        self.assertEqual(after['asset_order'], before['asset_order'])
        self.assertIn(ACT_SIGN, after['order'])
        self.assertIn(FACE_SIGN, after['order'])
        self.assertNotIn(DECOY, after['order'])
        activities = self.call('browse-desk-activities',
                               {'take': SHOT, 'limit': 50}, 'admin')
        kinds = [a['kind'] for a in activities['items']]
        self.assertIn('reorder', kinds)
        self.assertIn('partial_sign', kinds)
        self.assertIn('sign_attempt', kinds)

    def test_interrupted_generation_resumes_by_pack_code_without_second_pack(self):
        self.build_world()
        self.sign_both()
        body = {'code': 'PACK-RECOVER', 'take': SHOT, 'target': 32,
                'editor': 'action'}
        cp.FAULT_POINT = 'after_items'
        self.addCleanup(setattr, cp, 'FAULT_POINT', None)
        with self.assertRaises(RuntimeError):
            self.call('generate-candidate-pack', body)
        cp.FAULT_POINT = None
        # 中断后凭原包号仍能看到完整六格与先后（计划快照在第一阶段已落盘）。
        fetched = self.call('get-candidate-pack', {'code': 'PACK-RECOVER'}, 'viewer')
        self.assertEqual(len(fetched['frames']), 6)
        self.assertEqual(fetched['frames'][0]['frame_code'], ACT_SIGN)
        with connect(self.path) as conn:
            pack_rows = conn.execute(
                'SELECT COUNT(*) n FROM candidate_packs WHERE code=?',
                ('PACK-RECOVER',)).fetchone()['n']
            item_rows = conn.execute(
                'SELECT COUNT(*) n FROM candidate_pack_items WHERE pack_code=?',
                ('PACK-RECOVER',)).fetchone()['n']
            status = conn.execute(
                'SELECT status FROM candidate_packs WHERE code=?',
                ('PACK-RECOVER',)).fetchone()['status']
        self.assertEqual(pack_rows, 1)
        self.assertEqual(item_rows, 6)
        self.assertEqual(status, 'building')
        # 重试不新增第二包，结果与中断前计划一致。
        retry = self.call('generate-candidate-pack', body)
        self.assertEqual(retry['order'], fetched['order'])
        recovered = self.call('recover-candidate-pack',
                              {'code': 'PACK-RECOVER'}, 'operator')
        self.assertEqual(recovered['order'], fetched['order'])
        with connect(self.path) as conn:
            self.assertEqual(conn.execute(
                'SELECT COUNT(*) n FROM candidate_packs WHERE code=?',
                ('PACK-RECOVER',)).fetchone()['n'], 1)
            self.assertEqual(conn.execute(
                "SELECT status FROM candidate_packs WHERE code=?",
                ('PACK-RECOVER',)).fetchone()['status'], 'ready')
            self.assertEqual(conn.execute(
                'SELECT COUNT(*) n FROM candidate_pack_items WHERE pack_code=?',
                ('PACK-RECOVER',)).fetchone()['n'], 6)

    def test_prepare_then_recover_two_phase_flow(self):
        self.build_world()
        prepared = self.call('prepare-candidate-pack',
                              {'code': 'PACK-PREP', 'take': SHOT, 'target': 32},
                              'operator')
        self.assertEqual(len(prepared['frames']), 6)
        fetched = self.call('get-candidate-pack', {'code': 'PACK-PREP'}, 'viewer')
        self.assertEqual(fetched['order'], prepared['order'])
        done = self.call('recover-candidate-pack', {'code': 'PACK-PREP'}, 'operator')
        self.assertEqual(done['order'], prepared['order'])
        again = self.call('generate-candidate-pack',
                          {'code': 'PACK-PREP', 'take': SHOT, 'target': 32})
        self.assertEqual(again['order'], prepared['order'])

    def test_same_code_different_request_is_conflict(self):
        self.build_world()
        self.call('generate-candidate-pack', {'code': 'PACK-DUP', 'take': SHOT,
                                               'target': 32})
        self.rejected('generate-candidate-pack',
                      {'code': 'PACK-DUP', 'take': SHOT, 'target': 24},
                      'duplicate_pack')
        # 同包号同请求重试返回原包。
        retry = self.call('generate-candidate-pack',
                          {'code': 'PACK-DUP', 'take': SHOT, 'target': 32})
        self.assertEqual(len(retry['frames']), 6)

    def test_dirty_code_and_unknown_browse_filter_rejected(self):
        self.build_world()
        self.rejected('generate-candidate-pack',
                      {'code': ' bad / pack ', 'take': SHOT}, 'invalid_field')
        self.rejected('browse-candidate-packs', {'star_meter': 1},
                      'unknown_fields')
        self.rejected('sign-editor-first',
                      {'take': SHOT, 'editor': 'both', 'frame_code': ACT_SIGN},
                      'invalid_editor')

    def test_viewer_can_run_desk_and_pack_read_commands(self):
        self.build_world()
        self.sign_both()
        pack = self.call('generate-candidate-pack',
                          {'code': 'PACK-VIEWER', 'take': SHOT}, 'viewer')
        self.assertEqual(len(pack['frames']), 6)
        opened = self.call('record-frame-open',
                            {'take': SHOT, 'frame_code': ACT_SIGN}, 'viewer')
        self.assertGreaterEqual(opened['open_count'], 1)
        signs = self.call('get-editor-first-signs', {'take': SHOT}, 'viewer')
        self.assertEqual(signs['signs']['action']['frame_code'], ACT_SIGN)
        self.call('sign-editor-first',
                  {'take': SHOT, 'editor': 'action', 'frame_code': ACT_SIGN},
                  'viewer')

    def test_late_white_card_correction_freezes_old_pack(self):
        shot, card, curve = 'STORY-CORRECT', 'CARD-CORRECT', 'CURVE-CORRECT'
        stable = [
            ('F-S01', 4, 0.78, 0.10, 'S01.dpx'), ('F-S02', 8, 0.79, 0.11, 'S02.dpx'),
            ('F-S03', 12, 0.80, 0.09, 'S03.dpx'), ('F-S04', 16, 0.81, 0.08, 'S04.dpx'),
            ('F-S05', 40, 0.82, 0.12, 'S05.dpx'), ('F-S06', 44, 0.83, 0.10, 'S06.dpx'),
            ('F-S07', 48, 0.84, 0.13, 'S07.dpx'), ('F-S08', 52, 0.85, 0.14, 'S08.dpx'),
        ]
        self.call('register-take', {
            'code': shot, 'camera': 'CAM-C', 'start_frame': 0, 'end_frame': 63,
            'requested': 32, 'palette': 'paper-warm', 'beat': 4})
        self.call('register-white-card', {
            'code': card, 'take': shot, 'sensor': 'CAM-C',
            'lower': 0.30, 'median': 0.50, 'upper': 0.80, 'take_seen': 1,
            'witness': '更正前白卡'})
        self.call('register-ranking-curve', {
            'code': curve, 'card': card, 'desired': 0.75,
            'light_weight': 3.0, 'risk_weight': 2.0, 'stride_cost': 0.1,
            'max_error': 0.30})
        for code, frame, luma, occluded, asset in stable:
            self.call('register-backup-frame', {
                'code': code, 'take': shot, 'frame': frame,
                'palette': 'paper-warm', 'luma': luma, 'occluded': occluded,
                'asset': asset})
        # 这一格在旧卡下校准良好、位于缺帧拍位且低遮挡，旧包首格就是它。
        self.call('register-backup-frame', {
            'code': 'F-X', 'take': shot, 'frame': 32,
            'palette': 'paper-warm', 'luma': 0.66, 'occluded': 0.05,
            'asset': 'X-ASSET.dpx'})
        old = self.call('generate-candidate-pack',
                        {'code': 'PACK-CC-1', 'take': shot, 'target': 32})
        self.assertEqual(old['order'][0], 'F-X')
        self.assertEqual(old['frames'][0]['calibration']['card_revision'], 1)

        # 晚到的白卡更正：中位数抬到 0.72，F-X 的校正值跌出容差。
        revised = self.call('revise-white-card', {
            'code': card, 'if_revision': 1, 'take': shot, 'sensor': 'CAM-C',
            'lower': 0.30, 'median': 0.72, 'upper': 0.90, 'take_seen': 1,
            'witness': '晚到的白卡更正记录'})
        self.assertEqual(revised['revision'], 2)

        new = self.call('generate-candidate-pack',
                        {'code': 'PACK-CC-2', 'take': shot, 'target': 32})
        self.assertEqual(len(new['frames']), 6)
        self.assertNotIn('F-X', new['order'])
        self.assertTrue(all(f['calibration']['valid'] for f in new['frames']))
        self.assertTrue(all(f['calibration']['card_revision'] == 2
                            for f in new['frames']))

        # 旧包仍按当时六格与先后回看，F-X 与旧卡修订号原样保留。
        old_read = self.call('get-candidate-pack', {'code': 'PACK-CC-1'})
        self.assertEqual(old_read['order'][0], 'F-X')
        self.assertEqual(old_read['frames'][0]['calibration']['card_revision'], 1)
        self.assertEqual(old_read['order'], old['order'])
        with connect(self.path) as conn:
            snapshot = conn.execute(
                'SELECT result_snapshot FROM candidate_packs WHERE code=?',
                ('PACK-CC-1',)).fetchone()[0]
            self.assertIn('"card_revision": 1', snapshot)
            new_snapshot = conn.execute(
                'SELECT result_snapshot FROM candidate_packs WHERE code=?',
                ('PACK-CC-2',)).fetchone()[0]
            self.assertIn('"card_revision": 2', new_snapshot)

    def test_pure_builder_scale_32_shots_64_frames(self):
        timings = []
        for index in range(32):
            frames = [{
                'code': f'P{index:02d}-F{frame:02d}', 'frame': frame,
                'asset': f'P{index:02d}-M{frame:02d}.dpx',
                'luma': 0.4 + (frame % 20) / 100.0,
                'occluded': (frame % 11) / 100.0, 'palette': 'paper-warm',
            } for frame in range(64)]
            take = {'code': f'PERF-{index:02d}', 'start_frame': 0, 'end_frame': 63,
                    'requested': 32, 'beat': 4, 'camera': 'CAM-P', 'revision': 1}
            started = time.perf_counter()
            pack = cp.build_candidate_pack(frames, take=take, target=32,
                                            editor='balanced', code=f'PURE-{index}')
            timings.append((time.perf_counter() - started) * 1000)
            self.assertEqual(pack['count'], 6)
            self.assertEqual(len({f['asset'] for f in pack['frames']}), 6)
        fast = sum(duration < 12.0 for duration in timings)
        self.assertGreaterEqual(fast, 31,
                                f'timings(ms)={[round(t, 3) for t in timings]}')

    def test_alias_modules_share_core(self):
        from domain import candidate_pack, candidate_bundles, edit_packages
        from domain import editor_desk, frame_openings
        import candidate_packs as root_packs
        import desk as root_desk
        self.assertIs(candidate_pack.generate, cp.generate)
        self.assertIs(candidate_bundles.build_candidate_pack, cp.build_candidate_pack)
        self.assertIs(edit_packages.get_pack, cp.get_pack)
        self.assertIs(editor_desk.sign_first, __import__('domain.desk', fromlist=['sign_first']).sign_first)
        self.assertIs(frame_openings.record_open,
                      __import__('domain.desk', fromlist=['record_open']).record_open)
        self.assertIs(root_packs.generate, cp.generate)
        self.assertIs(root_desk.sign_first,
                      __import__('domain.desk', fromlist=['sign_first']).sign_first)
