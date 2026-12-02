"""告警检查脚本，供 cron 或 systemd timer 调用。

为什么不放在应用里跑后台任务：
    ① 应用一启动就跑定时任务，测试时会被触发，污染测试环境
    ② 多 worker 时会重复执行（虽然用 Redis 锁能挡住，但没必要）
    ③ 告警检查和业务请求解耦，出问题互不影响

用法（crontab，每分钟检查一次）：
    * * * * * cd /root/zero-to-tech/backend && /usr/bin/python3 check_alerts.py >> /var/log/textlab_alert.log 2>&1

退出码：
    0 = 一切正常
    1 = 有告警（方便 cron 邮件通知）
"""
import logging
import os
import sys

import redis

from monitor import acquire_check_lock, check_alerts

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)

logger = logging.getLogger("alert")


def main() -> int:
    cache = redis.Redis(
        host=os.getenv("REDIS_HOST", "localhost"),
        port=int(os.getenv("REDIS_PORT", 6379)),
        db=int(os.getenv("REDIS_DB", 0)),
        decode_responses=True,
        socket_connect_timeout=2,
    )

     # 多 worker / 多次调用时，只有一个进程真正发告警。
    # 锁 TTL 必须小于 cron 间隔（60 秒），否则下一次调度会被自己挡住。
    if not acquire_check_lock(cache, ttl_seconds=50):
        logger.info("another check is running, skip")
        return 0

    try:
        alerts = check_alerts(cache)
    except Exception:  # noqa: BLE001
        logger.exception("alert check failed")
        return 2
    finally:
        # 主动释放；万一进程中途崩了，靠 50 秒 TTL 兜底
        try:
            cache.delete("metrics:check_lock")
        except Exception:  # noqa: BLE001
            pass
    if not alerts:
        return 0

    for line in alerts:
        logger.warning(line)

    # 这里可以接邮件 / Server酱 / 钉钉 webhook。
    # 目前只写日志，留出接入点。
    webhook = os.getenv("ALERT_WEBHOOK_URL", "")
    if webhook:
        try:
            import httpx

            httpx.post(webhook, json={"text": "\n".join(alerts)}, timeout=5)
        except Exception:  # noqa: BLE001
            logger.exception("webhook push failed")

    return 1


if __name__ == "__main__":
    sys.exit(main())

