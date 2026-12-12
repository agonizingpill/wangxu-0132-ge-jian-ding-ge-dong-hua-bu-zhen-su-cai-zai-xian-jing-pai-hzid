#!/usr/bin/env python3
"""候选包性能基准：固定 300 个镜头、每镜 64 帧、两位剪辑连续打开 9600 次，
测量“返回六个候选”（生成与按包号回读）的延迟分位，验收 p95 <= 35ms。

用法：
    python3 scripts/bench_candidate_packs.py [--shots 300] [--frames 64]
                                            [--opens 9600] [--database PATH]
                                            [--requests 300] [--assert-p95]

默认在 /tmp 下建临时库；脚本只使用标准库与本仓库代码。
"""
import argparse
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from runtime import storage  # noqa: E402
from runtime.dispatch import invoke  # noqa: E402

P95_LIMIT_MS = 35.0


def percentile(sorted_values, ratio):
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = (len(sorted_values) - 1) * ratio
    low = int(position)
    high = min(low + 1, len(sorted_values) - 1)
    fraction = position - low
    return sorted_values[low] * (1 - fraction) + sorted_values[high] * fraction


def report(name, timings_ms):
    values = sorted(timings_ms)
    p50 = percentile(values, 0.50)
    p95 = percentile(values, 0.95)
    p99 = percentile(values, 0.99)
    print(f"[{name}] n={len(values)} "
          f"min={values[0]:.3f} p50={p50:.3f} p95={p95:.3f} "
          f"p99={p99:.3f} max={values[-1]:.3f} mean={statistics.mean(values):.3f} ms")
    return p95


def build_world(path, shots, frames_per_shot, open_events):
    conn = storage.connect(path)
    try:
        conn.execute("PRAGMA synchronous=NORMAL")
        take_rows, card_rows, curve_rows, frame_rows, open_rows = [], [], [], [], []
        for shot_index in range(shots):
            shot = f"PERF-{shot_index:03d}"
            take_rows.append((shot, 1, 0, "CAM-P", 0, frames_per_shot - 1,
                               frames_per_shot // 2, "paper-warm", 4))
            card = f"CARD-{shot_index:03d}"
            card_rows.append((card, 1, 0, shot, "CAM-P", 0.30, 0.50, 0.80, 1,
                              "perf white card"))
            curve = f"CURVE-{shot_index:03d}"
            curve_rows.append((curve, 1, 0, card, 0.75, 3.0, 2.0, 0.1, 0.30))
            for frame in range(frames_per_shot):
                # 确定性的亮度/遮挡分布，绝大多数通过容差，少量边缘格。
                luma = round(0.42 + ((frame * 37 + shot_index * 7) % 50) / 100.0, 4)
                occluded = round(((frame * 13 + shot_index) % 45) / 100.0, 4)
                code = f"P{shot_index:03d}-F{frame:02d}"
                asset = f"P{shot_index:03d}-M{frame:02d}.dpx"
                frame_rows.append((code, 1, 0, shot, frame, "paper-warm",
                                   luma, occluded, asset))
        conn.executemany(
            "INSERT INTO takes(code, revision, withdrawn, camera, start_frame, "
            "end_frame, requested, palette, beat) VALUES (?,?,?,?,?,?,?,?,?)",
            take_rows)
        conn.executemany(
            "INSERT INTO white_cards(code, revision, withdrawn, take, sensor, "
            "lower, median, upper, take_seen, witness) VALUES (?,?,?,?,?,?,?,?,?,?)",
            card_rows)
        conn.executemany(
            "INSERT INTO ranking_curves(code, revision, withdrawn, card, desired, "
            "light_weight, risk_weight, stride_cost, max_error) "
            "VALUES (?,?,?,?,?,?,?,?,?)", curve_rows)
        conn.executemany(
            "INSERT INTO exposures(code, revision, withdrawn, take, frame, palette, "
            "luma, occluded, asset) VALUES (?,?,?,?,?,?,?,?,?)", frame_rows)
        # 两位剪辑轮流打开：action / face 交替，9600 条流水全部落盘。
        for event_index in range(open_events):
            shot_index = event_index % shots
            frame = event_index % frames_per_shot
            editor = "action" if event_index % 2 == 0 else "face"
            open_rows.append((f"PERF-{shot_index:03d}",
                              f"P{shot_index:03d}-F{frame:02d}", frame,
                              f"P{shot_index:03d}-M{frame:02d}.dpx",
                              editor, "viewer"))
        conn.executemany(
            "INSERT INTO desk_open_events(take, frame_code, frame_number, asset, "
            "editor, role) VALUES (?,?,?,?,?,?)", open_rows)
        conn.commit()
        counts = {
            'takes': conn.execute('SELECT COUNT(*) FROM takes').fetchone()[0],
            'exposures': conn.execute('SELECT COUNT(*) FROM exposures').fetchone()[0],
            'opens': conn.execute('SELECT COUNT(*) FROM desk_open_events').fetchone()[0],
        }
        return counts
    finally:
        conn.close()


def time_call(command, body, path, role='viewer', repeats=1):
    timings = []
    for _ in range(repeats):
        started = time.perf_counter()
        invoke(command, body, role, path)
        timings.append((time.perf_counter() - started) * 1000.0)
    return timings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shots', type=int, default=300)
    parser.add_argument('--frames', type=int, default=64)
    parser.add_argument('--opens', type=int, default=9600)
    parser.add_argument('--requests', type=int, default=300)
    parser.add_argument('--database', default=None)
    parser.add_argument('--assert-p95', action='store_true',
                        help='exit 1 when generate p95 exceeds 35ms')
    args = parser.parse_args(argv)

    own_temp = args.database is None
    path = args.database or str(Path(tempfile.mkdtemp(prefix='candidate-bench-')) /
                                'bench.sqlite3')
    print(f'database: {path}')
    started = time.perf_counter()
    counts = build_world(path, args.shots, args.frames, args.opens)
    print(f'world built in {(time.perf_counter() - started) * 1000:.0f} ms: {counts}')

    # 预热（连接初始化快路径、语句缓存、WAL）。
    for i in range(12):
        shot = f'PERF-{i % args.shots:03d}'
        invoke('generate-candidate-pack',
               {'code': f'WARM-{i:03d}', 'take': shot, 'target': args.frames // 2},
               'viewer', path)

    generate_timings = []
    action_timings = []
    face_timings = []
    read_timings = []
    codes = []
    for i in range(args.requests):
        shot_index = i % args.shots
        shot = f'PERF-{shot_index:03d}'
        target = args.frames // 2
        code = f'PB-{i:05d}'
        started = time.perf_counter()
        pack = invoke('generate-candidate-pack',
                       {'code': code, 'take': shot, 'target': target},
                       'viewer', path)
        generate_timings.append((time.perf_counter() - started) * 1000.0)
        assert len(pack['frames']) == 6, pack
        assert len({f['asset'] for f in pack['frames']}) == 6
        codes.append(code)

        started = time.perf_counter()
        invoke('generate-candidate-pack',
               {'code': f'PA-{i:05d}', 'take': shot, 'target': target,
                'editor': 'action'}, 'viewer', path)
        action_timings.append((time.perf_counter() - started) * 1000.0)

        started = time.perf_counter()
        invoke('generate-candidate-pack',
               {'code': f'PF-{i:05d}', 'take': shot, 'target': target,
                'editor': 'face'}, 'viewer', path)
        face_timings.append((time.perf_counter() - started) * 1000.0)

        started = time.perf_counter()
        invoke('get-candidate-pack', {'code': code}, 'viewer', path)
        read_timings.append((time.perf_counter() - started) * 1000.0)

    p95_generate = report('generate balanced (six candidates)', generate_timings)
    report('generate action lens', action_timings)
    report('generate face lens', face_timings)
    p95_read = report('read-back by pack code', read_timings)

    # 纯引擎在 64 帧池上的单次规划耗时（不含连接/事务/审计）。
    from domain.candidate_packs import build_candidate_pack
    pure_timings = []
    for shot_index in range(args.shots):
        frames = [{
            'code': f'P{shot_index:03d}-F{frame:02d}', 'frame': frame,
            'asset': f'P{shot_index:03d}-M{frame:02d}.dpx',
            'luma': round(0.42 + ((frame * 37 + shot_index * 7) % 50) / 100.0, 4),
            'occluded': round(((frame * 13 + shot_index) % 45) / 100.0, 4),
        } for frame in range(args.frames)]
        take = {'code': f'PERF-{shot_index:03d}', 'start_frame': 0,
                'end_frame': args.frames - 1, 'requested': args.frames // 2,
                'beat': 4, 'camera': 'CAM-P', 'revision': 1}
        started = time.perf_counter()
        build_candidate_pack(frames, take=take, target=args.frames // 2,
                             editor='balanced', code=f'PURE-{shot_index}')
        pure_timings.append((time.perf_counter() - started) * 1000.0)
    report('pure planning over 64 frames', pure_timings)

    print(f'\nAcceptance: p95(generate six) <= {P95_LIMIT_MS}ms -> '
          f'{"PASS" if p95_generate <= P95_LIMIT_MS else "FAIL"} '
          f'(measured {p95_generate:.3f} ms)')
    print(f'Read-back p95: {p95_read:.3f} ms')
    if own_temp:
        print(f'(temporary database retained at {path} for inspection)')
    if args.assert_p95 and p95_generate > P95_LIMIT_MS:
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
