"""FastAPI 入口：代訂管理介面。"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app import config, license as license_mod, store, worker
from app.models import (
    AIRPORT_NAMES, AIRPORTS, BookingJob, Contact, Fare, Passenger, Trip,
)


RUNNABLE_STATUSES = {"pending", "no_availability", "failed", "cancelled"}

# 可由使用者手動切換的狀態。running / waiting_payment 由系統控制，不開放手動。
USER_SETTABLE_STATUSES = {
    "pending", "done", "no_availability", "failed", "cancelled",
}

# UI 表單可選的機場（model 層 AIRPORTS 仍接受全部，這裡只縮限選單）。
# 順序：北→中→南→離島
UI_AIRPORTS = ["TSA", "RMQ", "KHH", "KNH"]


def parse_input_date(s: str, allow_short: bool = True) -> str:
    """
    把使用者輸入的日期文字轉成 YYYY/MM/DD。

    接受：
      - 2026/04/30, 2026-04-30 → 原值
      - 4/30, 04/30（allow_short=True）→ 自動推年（今年或明年，若已過）
    """
    s = (s or "").strip().replace("-", "/")
    if not s:
        raise ValueError("日期空白")
    parts = s.split("/")
    today = date.today()
    try:
        if len(parts) == 3:
            y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
            date(y, m, d)  # validate
        elif len(parts) == 2 and allow_short:
            m, d = int(parts[0]), int(parts[1])
            cand = date(today.year, m, d)
            if cand < today:
                cand = date(today.year + 1, m, d)
            y = cand.year
        else:
            raise ValueError(f"日期格式錯誤 {s}（要 YYYY/MM/DD 或 MM/DD）")
    except ValueError:
        raise ValueError(f"日期格式錯誤 {s}")
    return f"{y:04d}/{m:02d}/{d:02d}"

logger = logging.getLogger(__name__)

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
TEMPLATES.env.globals["airport_names"] = AIRPORT_NAMES


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 授權驗證：失敗直接 sys.exit，FastAPI 不會 yield 起來
    license_mod.verify_or_exit()
    store.init_db()
    logger.info("DB 初始化完成")
    stale = store.reset_stale_running()
    if stale:
        logger.info("復原 %s 筆上次中斷的 running 任務 → pending", stale)
    worker.start_worker()
    logger.info("Worker 已啟動")
    yield
    worker.stop_worker()


app = FastAPI(lifespan=lifespan, title="Alrline 代訂管理")

# 提供截圖靜態檔
app.mount(
    "/screenshots",
    StaticFiles(directory=str(config.SCREENSHOTS_DIR)),
    name="screenshots",
)


# ---------- 頁面 ----------

@app.get("/", response_class=HTMLResponse)
async def index(request: Request, status: Optional[str] = None):
    jobs = store.list_jobs(status=status)
    running_ids = set(worker.running_job_ids())
    return TEMPLATES.TemplateResponse(
        "index.html",
        {
            "request": request,
            "jobs": jobs,
            "running_ids": running_ids,
            "filter_status": status,
            "worker_enabled": worker.STATE.enabled,
            "worker_running_count": len(running_ids),
            "counts": store.count_by_status(),
        },
    )


@app.get("/api/jobs")
async def api_jobs(status: Optional[str] = None):
    jobs = store.list_jobs(status=status)
    running = set(worker.running_job_ids())
    payload = {
        "worker": {
            "enabled": worker.STATE.enabled,
            "running_job_ids": sorted(running),
            "running_count": len(running),
        },
        "counts": store.count_by_status(),
        "filter_status": status,
        "jobs": [
            {
                "id": r.id,
                "customer_name": r.customer_name,
                "origin": r.origin,
                "origin_name": AIRPORT_NAMES.get(r.origin, r.origin),
                "destination": r.destination,
                "destination_name": AIRPORT_NAMES.get(r.destination, r.destination),
                "date_start": r.date_start,
                "date_end": r.date_end,
                "return_date": r.return_date,
                "return_date_end": r.return_date_end,
                "status": r.status,
                "tried_dates": r.tried_dates,
                "booked_date": r.booked_date,
                "running": r.id in running,
                "can_run": r.id not in running and r.status in RUNNABLE_STATUSES,
                "can_delete": r.id not in running,
            }
            for r in jobs
        ],
    }
    return JSONResponse(payload)


@app.get("/api/jobs/{job_id}")
async def api_job(job_id: int):
    row = store.get_job(job_id)
    if not row:
        raise HTTPException(404, "job not found")
    running = set(worker.running_job_ids())
    payment_file = (
        row.payment_screenshot.split("/")[-1] if row.payment_screenshot else None
    )
    return JSONResponse({
        "id": row.id,
        "customer_name": row.customer_name,
        "status": row.status,
        "tried_dates": row.tried_dates,
        "booked_date": row.booked_date,
        "payment_screenshot_file": payment_file,
        "error_message": row.error_message,
        "running": row.id in running,
        "can_run": row.id not in running and row.status in RUNNABLE_STATUSES,
        "can_delete": row.id not in running,
        "is_waiting_payment": row.status == "waiting_payment",
        "worker": {
            "enabled": worker.STATE.enabled,
            "running_job_ids": sorted(running),
            "running_count": len(running),
        },
    })


def _spec_to_form_values(spec: BookingJob) -> dict:
    """把 BookingJob 攤平成表單預填值（date 欄位用 YYYY-MM-DD 給 date picker）。"""
    pax = spec.passengers[0]
    fare = spec.fares[0] if spec.fares else None

    def to_date_input(s: Optional[str]) -> str:
        return s.replace("/", "-") if s else ""

    return {
        "customer_name": pax.full_name_zh or "",
        "id_number": pax.id_number or "",
        "birthday": to_date_input(pax.birthday),
        "title": pax.title,
        "mobile": spec.contact.mobile_number,
        "email": spec.contact.email,
        "trip_type": spec.trip_type,
        "origin": spec.outbound.origin,
        "destination": spec.outbound.destination,
        "depart_date": to_date_input(spec.outbound.depart_date),
        "depart_date_end": to_date_input(spec.outbound.depart_date_end),
        "return_date": to_date_input(spec.inbound.depart_date) if spec.inbound else "",
        "return_date_end": (
            to_date_input(spec.inbound.depart_date_end) if spec.inbound else ""
        ),
        "outbound_period": spec.outbound.prefer_period or "",
        "inbound_period": (spec.inbound.prefer_period or "") if spec.inbound else "",
        "fare_code": fare.code if fare else "ADT_FULL",
    }


def _build_spec_from_form(
    *, customer_name, id_number, birthday, title, mobile, email,
    trip_type, origin, destination, depart_date, depart_date_end,
    return_date, return_date_end, fare_code,
    outbound_period: str = "", inbound_period: str = "",
) -> BookingJob:
    """共用的 form → BookingJob 轉換，含日期格式檢查。失敗 raise HTTPException(400)。"""
    try:
        bday = parse_input_date(birthday, allow_short=False)
    except ValueError as e:
        raise HTTPException(400, f"出生日期格式錯誤: {e}（要 YYYY/MM/DD）")
    try:
        dep = parse_input_date(depart_date, allow_short=True)
    except ValueError as e:
        raise HTTPException(400, f"去程日期格式錯誤: {e}")
    dep_end = None
    if depart_date_end.strip():
        try:
            dep_end = parse_input_date(depart_date_end, allow_short=True)
        except ValueError as e:
            raise HTTPException(400, f"去程日期（迄）格式錯誤: {e}")
    ret = None
    ret_end = None
    if trip_type == "RT":
        if not return_date.strip():
            raise HTTPException(400, "RT 需填回程日期")
        try:
            ret = parse_input_date(return_date, allow_short=True)
        except ValueError as e:
            raise HTTPException(400, f"回程日期（起）格式錯誤: {e}")
        if return_date_end.strip():
            try:
                ret_end = parse_input_date(return_date_end, allow_short=True)
            except ValueError as e:
                raise HTTPException(400, f"回程日期（迄）格式錯誤: {e}")

    def _norm_period(p: str) -> Optional[str]:
        p = (p or "").strip().upper()
        return p if p in ("AM", "PM") else None

    outbound = Trip(
        origin=origin,
        destination=destination,
        depart_date=dep,
        depart_date_end=dep_end,
        prefer_period=_norm_period(outbound_period),
    )
    inbound = None
    if trip_type == "RT":
        inbound = Trip(
            origin=destination,
            destination=origin,
            depart_date=ret,
            depart_date_end=ret_end,
            prefer_period=_norm_period(inbound_period),
        )
    return BookingJob(
        trip_type=trip_type,
        outbound=outbound,
        inbound=inbound,
        passengers=[
            Passenger(
                title=title,
                full_name_zh=customer_name,
                birthday=bday,
                id_number=id_number,
                nationality="TW",
            )
        ],
        contact=Contact(mobile_number=mobile, email=email),
        fares=[Fare(code=fare_code, quantity=1)],
    )


@app.get("/new", response_class=HTMLResponse)
async def new_form(request: Request):
    return TEMPLATES.TemplateResponse(
        "new.html",
        {
            "request": request,
            "airports": UI_AIRPORTS,
            "mode": "new",
            "form_action": "/jobs",
            "page_title": "新增代訂任務",
            "submit_label": "建立任務",
            "values": {},
        },
    )


@app.get("/jobs/{job_id}/edit", response_class=HTMLResponse)
async def edit_form(request: Request, job_id: int):
    row = store.get_job(job_id)
    if not row:
        raise HTTPException(404, "job not found")
    if worker.is_job_running(job_id):
        raise HTTPException(409, "任務執行中，無法編輯")
    return TEMPLATES.TemplateResponse(
        "new.html",
        {
            "request": request,
            "airports": UI_AIRPORTS,
            "mode": "edit",
            "form_action": f"/jobs/{job_id}/edit",
            "page_title": f"編輯任務 #{job_id}",
            "submit_label": "儲存變更",
            "values": _spec_to_form_values(row.spec),
            "job_id": job_id,
        },
    )


@app.get("/jobs/{job_id}", response_class=HTMLResponse)
async def view_job(request: Request, job_id: int):
    row = store.get_job(job_id)
    if not row:
        raise HTTPException(404, "job not found")
    return TEMPLATES.TemplateResponse(
        "detail.html",
        {
            "request": request,
            "row": row,
            "spec": row.spec,
            "running": worker.is_job_running(job_id),
        },
    )


# ---------- 操作 ----------

@app.post("/jobs")
async def create_job_post(
    customer_name: str = Form(...),
    id_number: str = Form(...),
    birthday: str = Form(...),            # YYYY/MM/DD, strict
    title: str = Form("MR"),
    mobile: str = Form(...),
    email: str = Form(...),
    trip_type: str = Form("OW"),          # OW / RT
    origin: str = Form(...),
    destination: str = Form(...),
    depart_date: str = Form(...),         # MM/DD 或 YYYY/MM/DD
    depart_date_end: str = Form(""),
    return_date: str = Form(""),
    return_date_end: str = Form(""),
    fare_code: str = Form("ADT_FULL"),
    outbound_period: str = Form(""),
    inbound_period: str = Form(""),
):
    spec = _build_spec_from_form(
        customer_name=customer_name, id_number=id_number, birthday=birthday,
        title=title, mobile=mobile, email=email,
        trip_type=trip_type, origin=origin, destination=destination,
        depart_date=depart_date, depart_date_end=depart_date_end,
        return_date=return_date, return_date_end=return_date_end,
        fare_code=fare_code,
        outbound_period=outbound_period, inbound_period=inbound_period,
    )
    row = store.create_job(spec)
    return RedirectResponse(f"/jobs/{row.id}", status_code=303)


@app.post("/jobs/{job_id}/edit")
async def edit_job_post(
    job_id: int,
    customer_name: str = Form(...),
    id_number: str = Form(...),
    birthday: str = Form(...),
    title: str = Form("MR"),
    mobile: str = Form(...),
    email: str = Form(...),
    trip_type: str = Form("OW"),
    origin: str = Form(...),
    destination: str = Form(...),
    depart_date: str = Form(...),
    depart_date_end: str = Form(""),
    return_date: str = Form(""),
    return_date_end: str = Form(""),
    fare_code: str = Form("ADT_FULL"),
    outbound_period: str = Form(""),
    inbound_period: str = Form(""),
):
    row = store.get_job(job_id)
    if not row:
        raise HTTPException(404, "job not found")
    if worker.is_job_running(job_id):
        raise HTTPException(409, "任務執行中，無法編輯")
    spec = _build_spec_from_form(
        customer_name=customer_name, id_number=id_number, birthday=birthday,
        title=title, mobile=mobile, email=email,
        trip_type=trip_type, origin=origin, destination=destination,
        depart_date=depart_date, depart_date_end=depart_date_end,
        return_date=return_date, return_date_end=return_date_end,
        fare_code=fare_code,
        outbound_period=outbound_period, inbound_period=inbound_period,
    )
    if not store.update_spec(job_id, spec):
        raise HTTPException(404, "job not found")
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@app.post("/jobs/{job_id}/run")
async def run_job(job_id: int):
    if worker.is_job_running(job_id):
        raise HTTPException(409, "job 已在執行中")
    row = store.get_job(job_id)
    if not row:
        raise HTTPException(404)
    if row.status in ("running", "waiting_payment"):
        raise HTTPException(409, f"狀態不允許執行: {row.status}")
    # 觸發為 pending 讓 worker 或手動執行接手
    store.update_job(job_id, status="pending")
    asyncio.create_task(worker.run_job_now(job_id))
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@app.post("/jobs/{job_id}/delete")
async def delete(job_id: int):
    if worker.is_job_running(job_id):
        raise HTTPException(409, "正在執行中，無法刪除")
    store.delete_job(job_id)
    return RedirectResponse("/", status_code=303)


@app.post("/worker/pause")
async def worker_pause():
    worker.STATE.enabled = False
    return RedirectResponse("/", status_code=303)


@app.post("/worker/resume")
async def worker_resume():
    worker.STATE.enabled = True
    return RedirectResponse("/", status_code=303)


@app.post("/jobs/{job_id}/mark")
async def mark_status(
    request: Request,
    job_id: int,
    status: str = Form(...),
    pnr: str = Form(""),
):
    """使用者手動標示狀態。"""
    if status not in USER_SETTABLE_STATUSES:
        raise HTTPException(400, f"invalid status: {status}")
    row = store.get_job(job_id)
    if not row:
        raise HTTPException(404)
    # 只在搜尋/選機/旅客頁這種「真執行中」階段禁止；waiting_payment 允許手動標 done
    if row.status == "running":
        raise HTTPException(409, "任務執行中，無法手動改狀態")
    fields = {"status": status}
    if pnr:
        fields["pnr"] = pnr
    if status in ("done", "cancelled", "failed"):
        from datetime import datetime
        fields["finished_at"] = datetime.utcnow()
    store.update_job(job_id, **fields)
    # 使用者手動改為 done → 也要把這筆同步給發行端對帳
    if status == "done":
        try:
            worker.sync_order_to_remote(job_id)
        except Exception:
            logger.debug("[mark] 手動 done 後同步遠端失敗 job=%s", job_id, exc_info=True)
    # 從 fetch (XHR) 來的請求回 204；瀏覽器表單送出維持 303 redirect
    if request.headers.get("x-requested-with") == "fetch":
        return JSONResponse({"ok": True}, status_code=200)
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)
