# 驿口投袋·寄件柜健康转介

驿口把封装后未称重超限的寄件袋分流到自助柜和附近人工交接台。4 名站务根据柜门反馈冻结故障柜，收件员会收到真实可投格口或附步行距离的替代去向。

交接结果为含柜格姿态、凭证留存时限或跨站步行路径的投递转介单。

## 本地运行

使用 Python 3.11.2。应用只依赖标准库，SQLite 以 WAL 模式保存状态。
在新数据文件上运行演示。命令接受 JSON 文件，也可使用 `-` 从标准输入读取。

```sh
export CATALOG_DB=data/example.sqlite3
python3 -m app seed
python3 -m app demo
python3 -m app --actor demo-viewer --role viewer search examples/query.json
python3 -m app --actor demo-viewer --role viewer search examples/dirty-query.json
python3 -m app operate examples/operation.json --key sample-operation
python3 -m app --actor demo-viewer --role viewer search examples/after-query.json
python3 -m app deltas --limit 4
python3 -m unittest
```

新桥站交班对照情景（甲版 2000 次查到去向/1 次收件，乙版 2001 次/1 次且有一袋已选格）：

```sh
python3 -m app --db data/bridge.sqlite3 scenario --outcome received
python3 -m app --db data/bridge.sqlite3 --role viewer comparison
python3 -m app --db data/bridge.sqlite3 --role viewer referral-receipt examples/referral-receipt.json
python3 -m app --db data/bridge.sqlite3 handover examples/handover.json --key bridge-handover-1
```

`scenario` 在同一库内依次完成：灌入两版计数 → 发布交班对照栏（精确分数比较，
交班时刻乙版 `1/2001` 低于甲版 `1/2000`，配人甲版；粗舍入才会误报持平）→
一分钟后登记已选格那袋的收件/拒收并原样重试一次 → 回读最新乙版相对甲版的
升降方向。`received` 分支回读转为升（乙版 `2/2001`），`rejected` 分支保持降。

正常样例首条结果为 `BR-A02`。异常样例命令报告结构化输入错误。
可在已配置 pytest 的测试环境中运行 `pytest -q`。

## 业务流程

- 08:25 核对新桥站柜组遥测时间和封签袋尺寸。
- 08:30 推荐能按袋的可翻转姿态入格且仍空闲的格口。
- 08:32 两次关门异常令柜组暂停受理，查找环站值班台。
- 08:45 站务到点只开检修试格，回收带柜门版号的试投回执。
- 08:50 两次试投均通过才恢复正常接单，过期探测不能误开柜组。
- 08:55 收件员扫描已受理投袋单，空格立即变为在柜占用。

## HTTP 服务

通过环境变量传入三枚不同、长度至少 24 位的 ASCII 令牌。
`viewer` 可查询和反馈，`editor` 可导入和预演，`publisher` 可发布、回滚和审计。
`CATALOG_DB` 指定本地 SQLite 文件。`CATALOG_PORT` 可覆盖 Compose 的宿主机端口。

```sh
export CATALOG_VIEWER_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
export CATALOG_EDITOR_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
export CATALOG_PUBLISHER_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
docker compose up --build -d
```

默认 Compose 端口为 19819，健康检查为 `/healthz`。本地可运行 `python3 -m app serve --seed`。
可用接口见 [HTTP 字段](docs/http.md)，上线与回滚规则见 [变更发布](docs/releases.md)。

## 目录结构

```text
app/                  Python 应用入口、命令和 HTTP 服务
  access.py           三角色授权与请求身份
  cli*.py             JSON 子命令、输入解析和错误退出
  http_api.py         ThreadingHTTPServer 与请求并发上限
  protocol.py         版本化 HTTP 路由及 JSON 请求边界
  db.py / schema.py   SQLite WAL 初始化、事务和表约束
  inventory.py        有序输入、软撤回与草稿快照
  postings.py         版本化倒排词项及增量更新
  releases.py         发布代次、校验与回滚
  release_checks.py   样例预演及校验签名
  search.py           请求读取固定代次并分发给领域引擎
  mutations.py        在同一事务内执行领域操作和重新发布
  feedback.py        曝光与反馈登记
  journal.py         幂等回执和审计事件
  handover.py        转介甲乙版计数、精确完成率、交班对照栏快照与成效回读
  domain/            本业务查询、写入规则与演示数据
    contracts.py    项目约定、演示数据和可用操作
    engine.py       在线检索、推荐或答案选择
    workflow.py     业务变更校验及生成记录变更
    admission.py     查询和写入共用的业务规则
tests/               unittest 业务规则、并发、发布与端到端测试
examples/            正常查询、异常查询和上线操作 JSON
docs/                HTTP 合约和发布运行说明
Dockerfile           固定到 Python 3.11.2 的基础镜像
compose.yaml         API 服务和 SQLite 命名卷
requirements.txt     空依赖清单
pyproject.toml       工程元数据和可选 pytest 发现配置
```
