"""CLI 入口。

用法：
  python -m app.cli book data/jobs/wang.json
  python -m app.cli book data/jobs/wang.json --pause-at passenger
  python -m app.cli book data/jobs/wang.json --pause-seconds 300
  python -m app.cli validate data/jobs/wang.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from pathlib import Path

# 早一步載入 .env，後續 import 與 logging 都會吃到
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)

from app.models import BookingJob
from app.workflow import run_booking


def _resolve_log_level() -> int:
    """讀 .env 的 LOG_LEVEL；接受 DEBUG / INFO / WARNING / ERROR / CRITICAL。"""
    raw = (os.getenv("LOG_LEVEL") or "INFO").strip().upper()
    return getattr(logging, raw, logging.INFO)


def load_job(path: str) -> BookingJob:
    p = Path(path)
    if not p.exists():
        raise SystemExit(f"找不到 job 檔: {path}")
    data = json.loads(p.read_text(encoding="utf-8"))
    return BookingJob.model_validate(data)


def cmd_validate(args) -> int:
    job = load_job(args.job)
    job.validate_shape()
    print(f"✓ {args.job} 格式 OK")
    print(f"  trip_type={job.trip_type}")
    print(f"  去程: {job.outbound.origin} → {job.outbound.destination}  {job.outbound.depart_date}")
    if job.inbound:
        print(f"  回程: {job.inbound.origin} → {job.inbound.destination}  {job.inbound.depart_date}")
    print(f"  旅客: {len(job.passengers)} 人, 票: {sum(f.quantity for f in job.fares)} 張")
    return 0


def cmd_book(args) -> int:
    job = load_job(args.job)
    result = asyncio.run(
        run_booking(
            job,
            pause_at=args.pause_at,
            headless=args.headless,
            pause_seconds=args.pause_seconds,
        )
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=_resolve_log_level(), format="%(message)s")
    parser = argparse.ArgumentParser(prog="alrline")
    sub = parser.add_subparsers(dest="cmd", required=True)

    pv = sub.add_parser("validate", help="驗證 job JSON")
    pv.add_argument("job")
    pv.set_defaults(func=cmd_validate)

    pb = sub.add_parser("book", help="跑一筆代訂")
    pb.add_argument("job")
    pb.add_argument(
        "--pause-at",
        choices=["search", "flight", "confirm", "passenger", "payment", "none"],
        default="payment",
    )
    pb.add_argument("--pause-seconds", type=int, default=60)
    pb.add_argument("--headless", action="store_true", default=False)
    pb.set_defaults(func=cmd_book)

    pw = sub.add_parser("web", help="啟動 FastAPI 介面 (http://localhost:8000)")
    pw.add_argument("--host", default="127.0.0.1")
    pw.add_argument("--port", type=int, default=8000)
    pw.set_defaults(func=cmd_web)

    args = parser.parse_args(argv)
    return args.func(args)


def cmd_web(args) -> int:
    # 在 uvicorn 啟動前先做授權驗證，失敗直接退出（避免 lifespan 內 sys.exit
    # 被 asyncio 包裝後訊息被吃掉）。
    from app import license as license_mod  # 避免 module 載入時就連 DB
    license_mod.verify_or_exit()

    import uvicorn
    # 把 LOG_LEVEL 也傳給 uvicorn，避免它套自己的預設淹掉我們的設定
    uv_level = (os.getenv("LOG_LEVEL") or "info").strip().lower()
    if uv_level not in ("critical", "error", "warning", "info", "debug", "trace"):
        uv_level = "info"
    uvicorn.run(
        "app.web.main:app",
        host=args.host, port=args.port, reload=False,
        log_level=uv_level,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
