"""异步任务作业表的读写。

所有状态变更都落库（task_jobs），页面与接口只读这张表：
提交 -> queued，worker 开工 -> running，结束 -> success/failed。
即使 Celery result backend 里的内容丢了，作业历史仍然完整可查。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from app.db.models import TaskJob, TaskProgress, TaskRetry
from app.db.session import session_scope

KIND_LABELS = {
    "business_flow": "13 步业务闭环",
    "stress_suite": "10 场景压力测试",
    "master_agent": "Master Agent 多 Agent 协同",
    "specialist_agent": "专业 Agent 执行",
    "reconcile": "数据对账（13 项）",
    "seed_data": "模拟数据重建",
}


def new_job_no() -> str:
    return f"JOB-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:8].upper()}"


def create_job(kind: str, params: dict[str, Any], queue: str) -> dict:
    with session_scope() as s:
        job = TaskJob(
            job_no=new_job_no(),
            kind=kind,
            status="queued",
            params_json=json.dumps(params, ensure_ascii=False),
            queue=queue,
        )
        s.add(job)
        s.flush()
        return {"id": job.id, "job_no": job.job_no, "kind": job.kind, "status": job.status}


def attach_celery_id(job_no: str, celery_task_id: str) -> None:
    with session_scope() as s:
        job = s.execute(select(TaskJob).where(TaskJob.job_no == job_no)).scalar_one_or_none()
        if job:
            job.celery_task_id = celery_task_id


def link_retry(job_no: str, retry_of: str, reason: str = "") -> None:
    """记录「job_no 是从 retry_of 重试来的」，用于任务中心显示来源。"""
    with session_scope() as s:
        s.add(TaskRetry(job_no=job_no, retry_of=retry_of, reason=reason[:200],
                        created_at=datetime.now()))


def _retry_map(job_nos: list[str]) -> dict[str, str]:
    """一次查出这批任务各自的重试来源，避免逐行查询。"""
    if not job_nos:
        return {}
    with session_scope() as s:
        rows = s.execute(select(TaskRetry.job_no, TaskRetry.retry_of)
                         .where(TaskRetry.job_no.in_(job_nos))).all()
    return {job_no: retry_of for job_no, retry_of in rows}


def mark_running(job_no: str, worker: str = "") -> None:
    with session_scope() as s:
        job = s.execute(select(TaskJob).where(TaskJob.job_no == job_no)).scalar_one_or_none()
        if not job:
            return
        job.status = "running"
        job.started_at = datetime.now()
        if worker:
            job.worker = worker


def add_progress(job_no: str, stage: str, label: str, agent: str = "") -> None:
    """追加一条阶段进度。

    写失败不能拖垮任务本身：进度只是「让用户看到在干什么」，
    插不进去顶多前端少一行文案，不该让整次执行失败。
    """
    try:
        with session_scope() as s:
            last = s.execute(
                select(TaskProgress.seq)
                .where(TaskProgress.job_no == job_no)
                .order_by(TaskProgress.seq.desc())
                .limit(1)
            ).scalar_one_or_none()
            s.add(TaskProgress(job_no=job_no, seq=int(last or 0) + 1,
                               stage=stage[:32], label=label[:200], agent=agent[:40]))
    except Exception:  # noqa: BLE001 - 进度写失败不影响主流程
        return


def get_progress(job_no: str) -> list[dict]:
    try:
        with session_scope() as s:
            rows = s.execute(
                select(TaskProgress).where(TaskProgress.job_no == job_no).order_by(TaskProgress.seq)
            ).scalars().all()
            return [{"seq": r.seq, "stage": r.stage, "label": r.label, "agent": r.agent,
                     "at": r.created_at.isoformat(sep=" ", timespec="seconds") if r.created_at else ""}
                    for r in rows]
    except Exception:  # noqa: BLE001 - 表还没迁移时不要让接口 500
        return []


def mark_finished(job_no: str, status: str, result: Any = None, error: str = "") -> None:
    with session_scope() as s:
        job = s.execute(select(TaskJob).where(TaskJob.job_no == job_no)).scalar_one_or_none()
        if not job:
            return
        job.status = status
        job.finished_at = datetime.now()
        if job.started_at:
            job.duration_ms = int((job.finished_at - job.started_at).total_seconds() * 1000)
        if result is not None:
            try:
                job.result_json = json.dumps(result, ensure_ascii=False, default=str)
            except TypeError:
                job.result_json = json.dumps({"repr": repr(result)}, ensure_ascii=False)
        job.error = error[:2000]


def get_job(job_no_or_id: str, with_result: bool = True) -> dict | None:
    with session_scope() as s:
        job = None
        if str(job_no_or_id).upper().startswith("JOB-"):
            job = s.execute(select(TaskJob).where(TaskJob.job_no == job_no_or_id)).scalar_one_or_none()
        else:
            try:
                job = s.get(TaskJob, int(job_no_or_id))
            except (TypeError, ValueError):
                job = None
        if not job:
            return None
        data = _to_dict(job)
        data["retry_of"] = _retry_map([job.job_no]).get(job.job_no, "")
    if not with_result:
        data.pop("result", None)
    return data


def list_recent(limit: int = 50, kind: str = "", status: str = "") -> list[dict]:
    with session_scope() as s:
        q = select(TaskJob).order_by(TaskJob.id.desc()).limit(max(1, min(limit, 200)))
        if kind:
            q = q.where(TaskJob.kind == kind)
        if status:
            q = q.where(TaskJob.status == status)
        jobs = s.execute(q).scalars().all()
        out = [_to_dict(j, with_result=False) for j in jobs]
    origins = _retry_map([j["job_no"] for j in out])
    for item in out:
        item["retry_of"] = origins.get(item["job_no"], "")
    return out


def counts_by_status() -> dict[str, int]:
    from sqlalchemy import func

    with session_scope() as s:
        rows = s.execute(
            select(TaskJob.status, func.count(TaskJob.id)).group_by(TaskJob.status)
        ).all()
    return {status: int(n) for status, n in rows}


def _utc_to_local_str(dt: datetime | None) -> str:
    """created_at 统一按本地时间输出。

    TaskJob.created_at 的默认值是 datetime.utcnow（naive UTC），而 started_at /
    finished_at 都是 datetime.now()（本地时间）。同一条记录混两种时区，前端把
    17:24 刚跑完的任务显示成「12-02 09:24 · 8 小时前」。这里在输出时统一换算成
    本地时间（不带时区后缀，保持原有字符串格式，不需要改前端）。
    """
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")


def _to_dict(job: TaskJob, with_result: bool = True) -> dict:
    data = {
        "job_no": job.job_no,
        "kind": job.kind,
        "kind_label": KIND_LABELS.get(job.kind, job.kind),
        "status": job.status,
        "queue": job.queue,
        "worker": job.worker,
        "celery_task_id": job.celery_task_id,
        "duration_ms": job.duration_ms,
        "created_at": _utc_to_local_str(job.created_at),
        "started_at": job.started_at.isoformat(sep=" ", timespec="seconds") if job.started_at else "",
        "finished_at": job.finished_at.isoformat(sep=" ", timespec="seconds") if job.finished_at else "",
        "error": job.error,
        "retry_of": "",
    }
    try:
        data["params"] = json.loads(job.params_json or "{}")
    except json.JSONDecodeError:
        data["params"] = {}
    if with_result:
        try:
            data["result"] = json.loads(job.result_json) if job.result_json else None
        except json.JSONDecodeError:
            data["result"] = None
        # 进度只在单任务查询时带（列表页 50 行不需要，避免 N+1）
        data["progress"] = get_progress(job.job_no)
    return data
