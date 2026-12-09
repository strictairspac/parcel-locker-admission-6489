import argparse
import os

from app.domain.contracts import PROFILE


def parser():
    root = argparse.ArgumentParser(prog="python3 -m app", description=PROFILE["summary"])
    root.add_argument("--db", default=os.environ.get("CATALOG_DB", "data/catalog.sqlite3"),
                      help="SQLite state file")
    root.add_argument("--actor", default="local-operator")
    root.add_argument("--role", choices=("editor", "publisher", "viewer"), default="publisher")
    commands = root.add_subparsers(dest="command", required=True)
    for name, help_text in {
        "seed": "Load the local sample data", "profile": "Print fields and operation names",
        "demo": "Run the sample catalog and query cases", "status": "Check database and active generation",
        "releases": "Inspect release and policy history",
    }.items():
        commands.add_parser(name, help=help_text)
    search = commands.add_parser("search", help="Run a query from JSON")
    search.add_argument("input")
    search.add_argument("--observe", action="store_true")
    preview = commands.add_parser("preview", help="Preview a staged policy on a draft snapshot")
    preview.add_argument("input")
    for name in ("ingest", "stage", "publish", "rollback", "operate"):
        edit = commands.add_parser(name, help="Apply a versioned JSON change")
        edit.add_argument("input")
        edit.add_argument("--key", required=True, help="Retry key, unique per actor")
    responses = commands.add_parser("feedback", help="Record feedback on a visible result")
    responses.add_argument("input")
    metrics = commands.add_parser("measurements", help="Read indicators for a released version")
    metrics.add_argument("generation", type=int)
    changes = commands.add_parser("deltas", help="Page through staged change metadata")
    changes.add_argument("--after", type=int, default=0)
    changes.add_argument("--ceiling", type=int)
    changes.add_argument("--limit", type=int, default=25)
    events = commands.add_parser("audit", help="Read the mutation trail")
    events.add_argument("--after", type=int, default=0)
    ref_events = commands.add_parser("referral-events",
                                     help="批量登记转介查到去向、已选格与回执记录")
    ref_events.add_argument("input", nargs="?", help="JSON 事件文件，- 表示标准输入")
    ref_events.add_argument("--key", help="幂等键，同账号同键重放读回原结果")
    receipt = commands.add_parser("referral-receipt",
                                  help="登记一单收件/拒收回执，重试不重复计件")
    receipt.add_argument("input", nargs="?", help="JSON 回执文件，- 表示标准输入")
    receipt.add_argument("--key", help="幂等键，同账号同键重放读回原结果")
    handover = commands.add_parser("handover",
                                   help="发布下一版转介并冻结新桥站交班对照栏")
    handover.add_argument("input", nargs="?", help="可选 JSON 请求，缺省为空对象")
    handover.add_argument("--key", help="幂等键，同账号同键重放读回原结果")
    comparison = commands.add_parser("comparison",
                                     help="读取新班对照栏与乙版最新完成率回读")
    comparison.add_argument("--handover-no", type=int, default=None)
    scenario = commands.add_parser("scenario",
                                   help="重演新桥站甲版2000/乙版2001交班与一分钟回执")
    scenario.add_argument("--outcome", choices=("received", "rejected"), default="received")
    serve = commands.add_parser("serve", help="Start the standard-library HTTP service")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", default=8000, type=int)
    serve.add_argument("--seed", action="store_true")
    return root
