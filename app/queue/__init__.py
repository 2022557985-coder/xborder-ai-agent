"""异步任务队列（Celery + Redis）。

目录职责
- celery_app.py : Celery 应用与配置，broker/backend 均用 Redis
- tasks.py      : 真正的任务函数（闭环、压测、Master/专业 Agent、数据重建）
- jobstore.py   : 任务表读写（提交、置运行中、写结果、查状态）
- dispatcher.py : 对上层暴露的统一入口 submit / status / queue_health
"""

from app.queue.dispatcher import (  # noqa: F401
    QueueUnavailable,
    cancel_job,
    job_status,
    list_jobs,
    queue_health,
    retry_job,
    submit,
)
