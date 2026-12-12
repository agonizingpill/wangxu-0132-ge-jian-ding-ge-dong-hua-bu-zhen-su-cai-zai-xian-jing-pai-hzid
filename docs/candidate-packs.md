# 候选包：六格替补与剪辑台首签

两位剪辑为同一个失格镜头找替补帧：动作剪辑先看靠近起跳拍的素材（节拍距离优先），
脸面剪辑先看遮挡较少的素材（遮挡率优先）。两人各锁定一格“首签”，但都不签完整包；
同一格可能被连续打开上百次却从未落签。候选包选片**只承认当前可用且校准有效的
去重原片与两格首签锚点**，打开、换序、未签完的流水一律不进入评分。

## 命令（均对 admin/operator/viewer 开放）

| 命令 | 作用 |
|---|---|
| `generate-candidate-pack` | 按 `take`（镜头）与 `target`（缺帧拍位，默认取 `take.requested`）生成一包六个候选并按 `code`（包号）持久化；同包号同请求幂等返回原包 |
| `prepare-candidate-pack` / `open-candidate-pack` | 两阶段生成的受理阶段：完整六格有序计划先落盘（`building`） |
| `recover-candidate-pack` / `resume-candidate-pack` | 凭原包号续作中断的包，补齐槽位并定稿，不新增第二包 |
| `get-candidate-pack` / `get-candidate-package` / `read-candidate-pack` | 在剪辑台按包号回读当时冻结的六格与先后 |
| `browse-candidate-packs` | 按 `take`/`editor`/`status` 分页列出包号 |
| `revisions-candidate-pack` | 包生命周期与六个槽位投影 |
| `record-frame-open` / `open-candidate-frame` | 记录一次打开，返回该格与该镜头累计打开次数（计数只增） |
| `frame-open-stats` / `browse-frame-opens` | 按格汇总打开次数；`browse-open-events` 看原始流水 |
| `record-candidate-reorder` / `reorder-candidates` | 记录换序（只追加，不影响选片） |
| `sign-editor-first` / `confirm-first-sign` | 记录某剪辑（`editor`: `action`/`face`，也接受“动作剪辑/脸面剪辑/animator/colorist…”等方言）的第一格首签；`(take, editor)` 锁定，重复或异格尝试只记活动事件、不改写 |
| `get-editor-first-signs` | 按镜头回读两格首签 |
| `sign-candidate-item` | 记录包内单格签批（整包未签完的流水） |
| `browse-desk-activities` | 复核换序/签批尝试流水 |

命令名与字段名保留了大量同义别名（如 `generate-edit-bundle`、`create-candidate-package`、
`get-pack`、`record-frame-view`、`register-first-signature` 等），同一处理器、同一契约。
直接调用也可用纯函数 `domain.candidate_packs.build_candidate_pack(frames, take=..., target=...)`
或双入口 `domain.candidate_packs.candidate_pack(conn, body, role)`。

## 请求与响应要点

```json
{
  "code": "PACK-A17-01",
  "take": "A17",
  "target": 112,
  "editor": "action"
}
```

* `editor` 缺省为 `balanced`（综合校准误差 + 节拍间距 + 遮挡的精排序）；
  `action` 以 `beat_distance`（到缺帧拍位的拍数）排序并把动作首签锚到第 1 位；
  `face` 以 `occluded` 升序排序并把脸面首签锚到第 1 位。
* 响应顶层 `frames`/`candidates`/`items` 是请求视角下的六格（含 `position` 1..6、
  `frame_code`、`asset`、`luma`、`occluded`、`scores`、`reasons`、`anchor`、
  `registration_codes`、`calibration`），`order`/`frame_codes` 是先后编码，
  `assets` 是去重素材序；`lens_orders` 同时给出三种视角各自的六格序；
  `anchors`/`first_signs` 给出两格首签及其位置。
* 选片门槛：未撤回（`exposures.withdrawn=0`）、属于该镜头；校准链
  （`white_cards` + `ranking_curves`，可在请求中用 `card`/`curve` 指定，
  缺省取该镜头当前最新有效政策）必须适用且通过曲线容差；同一 `asset` 的多条
  登记合并为一个候选位，槽位保留全部 `registration_codes` 与 `registration_count`。
  被排除的格在 `excluded` 中带原因（如 `luma_outside_curve_tolerance`）。
* 打开次数、换序、包内签批与首签的重复尝试**不进入**任何评分键；
  响应 `policy.open_records_used=false`。

## 恢复与更正快照

* 包表头 `candidate_packs` 与槽位表 `candidate_pack_items` 在生成时写入；
  计划快照 `plan_snapshot` 在第一阶段即包含完整六格与先后。进程在任一点中断后，
  凭原包号 `get-candidate-pack` 仍能读到六格与先后；同包号重试走幂等续作，
  `candidate_packs` 中该包号始终只有一行、槽位始终六行。同包号搭配不同
  `take/target/editor` 返回 `duplicate_pack`。
* 每个槽位冻结生成当时的校准结论与版本（`calibration.card_revision`/
  `curve_revision`、残差等），整包响应写入 `result_snapshot`。晚到的白卡更正
  （`revise-white-card` 升修订号）使某格跌出容差后，**新包**不再收录该格；
  **旧包**按 `result_snapshot` 原样回看，不受后续修订影响。

## 性能

热路径为少量索引查询 + 每镜 ≤64 行的纯 Python 评分（纯规划约 0.2–0.5 ms/镜）。
`runtime.storage.transaction` 按线程复用 SQLite 连接并对已应用的迁移走快路径，
WAL 下使用 `synchronous=NORMAL`。基准 `scripts/bench_candidate_packs.py`
固定 300 镜头、每镜 64 帧、9600 条打开流水，在本容器内通过真实派发器测得
生成六候选 p95 约 3–9 ms、按包号回读 p95 约 2 ms（HTTP 环路 p95 生成约 7 ms），
远低于 35 ms 门槛；运行：

```sh
python3 scripts/bench_candidate_packs.py --assert-p95
```

## 测试

```sh
python3 -m unittest discover
python3 -m pytest -q
```

`tests/test_candidate_packs_story.py` 覆盖六格去重、双视角排序与首签锚定、
101 次打开不改变依据、中断恢复幂等、白卡更正的新旧快照隔离、权限与脏输入、
别名模块一致性和 32×64 纯函数性能。
