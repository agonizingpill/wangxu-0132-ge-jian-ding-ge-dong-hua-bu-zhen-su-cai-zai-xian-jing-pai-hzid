# 格间 · 定格动画补帧素材在线精排

虚构的绒山纸偶动画组有两个机位、四位摄像和一名剪辑。灯位记录、自备亮卡测量和备份帧分散保存，曾把另一条灯位的补帧带进后期。格间关联镜头、实际帧、光照校准和排序政策，再给剪辑台出带版本的候选包。

查询围绕停格拍摄的失格镜头与替帧素材，交付可供剪辑导入且附校准依赖的镜头候选包。候选画面只有在原机位、近时距和当前校准适用时参与排名。

## 启动和复盘

需要 Python 3.11.2。以下命令在仓库根目录运行。

```sh
python3 -m app seed
python3 -m app demo
python3 -m app call replacement-neighborhood --role viewer --body '{"code":"A17","target":130}'
python3 -m unittest
docker compose up -d --build --wait
curl http://127.0.0.1:19811/health
```

服务 HTTP 的 `POST /session` 接受 `role` 和 `password` 并发放短期令牌。以 `Authorization: Bearer` 提交到 `POST /commands/<命令>`。`GET /commands` 列出当前权限范围。演示账号为 `admin`、`operator`、`viewer`，默认密码分别为 `admin-demo`、`operator-demo`、`viewer-demo`。

## 业务命令

| 模块 | 命令 | 用途 |
|---|---|---|
| 镜头范围 | `replacement-neighborhood` | 按拍摄节拍找可替换邻域，拒绝镜外候选。 |
| 备份实拍帧 | `scan-backup-frames` | 按同镜头及色盘筛选备份帧，对高遮挡保留缺帧原因。 |
| 亮卡测量 | `correct-luma` | 按当前机位测量用三分位分段线性插值，信号修订后返回未校准。 |
| 剪辑排序政策 | `rank-exposure-candidates` | 以测量误差、遮挡率及帧间距精排，显示每项惩罚。 |
| 候选剪辑包 | `resolve-edit-bundle` | 通过排名政策、白卡及帧版本再验后向剪辑交付引用。 |

在线算法采用白平衡分位插值、节拍邻域和遮挡惩罚。有效记录、修订证据和操作回执经 SQLite WAL 持久化；命令执行和审计提交在同一事务。接口可用相应 `get-*`、`browse-*` 和 `revisions-*` 命令复核旧值与修订来源。

`fixtures/day.json` 包含虚构业务样例、操作和预期响应。第二次运行 `seed` 保留在线修订。`demo` 使用独立临时数据库并逐步输出 JSON。

容器包含 API、HTTP 网关、后台检查、SQLite 一致性备份与审计处理。默认数据库为 `data/service.sqlite3`。本地操作与容器的配置方法见 [运行手册](docs/operating.md)。项目采用 [MIT License](LICENSE)。
