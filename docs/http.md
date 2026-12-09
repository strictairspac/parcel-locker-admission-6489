# HTTP 字段

启动前设置 CATALOG_VIEWER_TOKEN、CATALOG_EDITOR_TOKEN 和 CATALOG_PUBLISHER_TOKEN，三个值须各不相同且至少 24 字符。
通过 Authorization: Bearer … 传递凭据。服务监听回环地址时，可直接从同机调用。各角色可用 CATALOG_<ROLE>_ACTOR 绑定稳定业务账号。

| 方法 | 路径 | 输入或作用 |
|---|---|---|
| GET | /healthz | 运行时版本、SQLite 日志模式和当前发布 |
| GET | /v1/profile | 项目场景、查询样例和操作名称 |
| POST | /v1/search | query 对象和可选 observe 布尔值，记录曝光后返回 impression_id |
| POST | /v1/feedback | impression_id、item_id、event |
| GET | /v1/deltas | after、ceiling、limit，游标页只含变更元数据 |
| GET | /v1/releases | 版本、策略摘要和草稿状态 |
| POST | /v1/preview | revision、可选 examples 数组 |
| POST | /v1/ingest | 一个或多个具备 id 和单调 sequence 的 events |
| POST | /v1/stage | policy 对象 |
| POST | /v1/publish | revision、expected_generation、可选校验字段 |
| POST | /v1/rollback | expected_generation、target_generation |
| POST | /v1/operate | command、payload、expected_generation |
| GET | /v1/audit | after |
| GET | /v1/measurements | generation |
| POST | /v1/referral/events | 批量登记转介记录：edition（A/甲版、B/乙版）、referral_id、kind（found 查到去向、selected 已选格、received 收件、rejected 拒收） |
| POST | /v1/referral/receipt | 单袋回执：edition、referral_id（或 bag_id/claim）、outcome（received/rejected）；自然键去重，重试不重复计件 |
| POST | /v1/handover | 发布下一版转介即交班，同一事务冻结甲/乙两版同刻次数与精确完成率，生成新班对照栏（publisher） |
| GET | /v1/handover | 最新交班对照栏与乙版最新成效回读；可选 handover_no 读指定交班 |
| GET | /v1/referral/comparison | 同 /v1/handover 的对照视图（可选 handover_no） |
| GET | /v1/referral/stats | 甲/乙两版当前计数与精确完成率 |
| POST | /v1/referral/scenario | 重演新桥站 2000/2001 交班情景，payload.outcome 为 received 或 rejected（publisher） |

变更请求需指定 Idempotency-Key。同账号使用相同键重放内容会读回原结果。换内容须换键。
输入错误、未授权、版本冲突分别返回 400、401/403、409。错误响应带 error 和 message。

## 交班对照与完成率口径

- 完成率 = 确认收件次数 / 查到去向次数。甲版 `1/2000` 与乙版 `1/2001` 必须用整数分数交叉相乘比较：`1*2001 > 1*2000`，故交班时刻乙版**低于**甲版（`direction=down`），配人给甲版；`round(rate, 6)` 或百分比保留两位会把两者都显示成 `0.0005` / `0.05` 而误报持平，响应中的 `coarse_rounding` 保留这一舍入证据，但 `direction`、`verdict`、`staff_edition` 只由精确比较决定。
- 每次 `POST /v1/handover` 写入一条不可变对照栏：`column.b_received_at_handover` 等字段冻结交班那一刻的次数，`comparison` 内嵌同一刻的完整指标；晚到回执只改变 `latest` 与 `readback`，不改写快照。
- `GET /v1/handover` 的 `readback.latest_direction` 把**最新乙版**完成率与对照栏中冻结的甲版比较，取值 `up`/`down`/`flat`，并给出 `rose_vs_a`、`fell_vs_a` 与逐字段 delta。例如已选格那袋一分钟后确认收件，乙版变为 `2/2001`，回读方向由交班时的 `down` 转为 `up`，而对照栏仍记乙版交班时收件 1 次。
- 回执按 `(edition, referral_id, kind)` 唯一约束去重；相同回执重发返回 `recorded=false`，并发重试只有一笔计件。需要整请求重放时再带 `Idempotency-Key`，同键不同内容返回 409。
- 四人并发查询走只读 WAL 事务与索引聚合；情景数据规模（2000/2001）下查询第 95 百分位远低于 450ms。

命令行可直接重演完整情景（含一分钟后回执与一次重试）：

```sh
python3 -m app --db data/bridge.sqlite3 scenario --outcome received   # 或 rejected
python3 -m app --db data/bridge.sqlite3 --role viewer comparison
python3 -m app --db data/bridge.sqlite3 --role viewer referral-receipt examples/referral-receipt.json
```

