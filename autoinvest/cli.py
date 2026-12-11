import argparse
import json
import sys
from pathlib import Path

from .collect import collect
from .config import data_dir, load_config
from .exporter import export_xlsx
from .legacy import import_excel
from .report import build_report
from .store import Store
from .account import effective_config


def main(argv=None):
    parser = argparse.ArgumentParser(description="PortfolioTrace 本地投资研究（不下单）")
    parser.add_argument("--config")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("validate")
    sub.add_parser("init")
    imp = sub.add_parser("import-excel")
    imp.add_argument("path")
    fetch = sub.add_parser("fetch")
    fetch.add_argument("--backfill", action="store_true")
    fetch.add_argument("--intraday", action="store_true")
    serve = sub.add_parser("serve")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--no-scheduler", action="store_true")
    export = sub.add_parser("export")
    export.add_argument("path")
    export.add_argument("--previews")
    sub.add_parser("report")
    sub.add_parser("check")
    args = parser.parse_args(argv)
    config = load_config(args.config)
    if args.command == "validate":
        print("配置校验通过；真实交易关闭")
        return 0
    store = Store(data_dir())
    if args.command != 'serve':
        config=effective_config(store, config)
    if args.command == "init":
        print("数据库已准备: " + str(store.path))
    elif args.command == "import-excel":
        print(json.dumps(import_excel(store, args.path), ensure_ascii=False, indent=2))
    elif args.command == "fetch":
        result = collect(store, config, "intraday" if args.intraday else "daily", args.backfill)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "ok" else 2
    elif args.command == "serve":
        import uvicorn
        from .server import create_app
        uvicorn.run(create_app(store, config, scheduler=not args.no_scheduler), host="127.0.0.1", port=args.port)
    elif args.command == "export":
        print(export_xlsx(build_report(store, config), args.path, args.previews))
    elif args.command == "report":
        print(json.dumps(build_report(store, config), ensure_ascii=False, indent=2))
    elif args.command == "check":
        from .quality import check
        result = check(store, config)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if not result["errors"] else 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
