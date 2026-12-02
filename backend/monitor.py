"""轻量监控：请求量、错误率、平均耗时，超阈值告警。

为什么不用 Prometheus + Grafana：
    2C2G 单机，Prometheus 本身要吃 200MB+ 内存，Grafana 又是一个进程。
    这个项目只需要回答一个问题——"服务现在是不是变慢了 / 开始报错了"，
    用 Redis 存最近几分钟的计数就够。

Redis 里存什么（每分钟一组，TTL 1 小时）：
    metrics:req:{YYYYMMDDHHMM}   请求总数
    metrics:err:{YYYYMMDDHHMM}   5xx 数量
    metrics:lat:{YYYYMMDDHHMM}   总耗时（毫秒累加，用来算平均）

设计原则：监控失败不能影响主流程。
    所有写操作都包在 try/except 里——Redis 挂了，业务照常跑，只是没有指标。
"""
import logging
from datetime import UTC, datetime, timedelta

logger = logging.getLogger(__name__)

WINDOW_MINUTES = 5          # 统计最近几分钟
KEY_TTL_SECONDS = 3600      # 单个分钟桶保留 1 小时
ERROR_RATE_THRESHOLD = 0.05  # 错误率超过 5% 告警
LATENCY_THRESHOLD_MS = 1000  # 平均耗时超过 1 秒告警
MIN_SAMPLES_FOR_ALERT = 20   # 样本太少不告警，避免刚启动误报


def _minute_bucket(offset_minutes: int = 0) -> str:
    """返回 (当前时间 - offset 分钟) 的分钟桶后缀。"""
    ts = datetime.now(UTC) - timedelta(minutes=offset_minutes)
    return ts.strftime("%Y%m%d%H%M")


def record_request(cache, path: str, status_code: int, elapsed_ms: int) -> None:
    """记录一次请求。任何异常都吞掉——监控不能拖垮业务。"""
    if cache is None:
        return
    try:
        bucket = _minute_bucket()
        pipe = cache.pipeline()
        pipe.incr(f"metrics:req:{bucket}")
        pipe.expire(f"metrics:req:{bucket}", KEY_TTL_SECONDS)
        pipe.incrby(f"metrics:lat:{bucket}", max(0, int(elapsed_ms)))
        pipe.expire(f"metrics:lat:{bucket}", KEY_TTL_SECONDS)
        if status_code >= 500:
            pipe.incr(f"metrics:err:{bucket}")
            pipe.expire(f"metrics:err:{bucket}", KEY_TTL_SECONDS)
        pipe.execute()
    except Exception:  # noqa: BLE001 - 监控失败不影响请求
        logger.debug("metrics write failed", exc_info=True)


def collect_metrics(cache, window_minutes: int = WINDOW_MINUTES) -> dict:
    """汇总最近 window_minutes 分钟的指标。"""
    empty = {
        "window_minutes": window_minutes,
        "requests": 0,
        "errors": 0,
        "error_rate": 0.0,
        "avg_latency_ms": 0.0,
    }
    if cache is None:
        return empty
    try:
        requests = errors = latency = 0
        for offset in range(window_minutes):
            bucket = _minute_bucket(offset)
            req = cache.get(f"metrics:req:{bucket}")
            err = cache.get(f"metrics:err:{bucket}")
            lat = cache.get(f"metrics:lat:{bucket}")
            requests += int(req or 0)
            errors += int(err or 0)
            latency += int(lat or 0)
    except Exception:  # noqa: BLE001
        logger.debug("metrics read failed", exc_info=True)
        return empty

    return {
        "window_minutes": window_minutes,
        "requests": requests,
        "errors": errors,
        "error_rate": round(errors / requests, 4) if requests else 0.0,
        "avg_latency_ms": round(latency / requests, 1) if requests else 0.0,
    }


def check_alerts(cache) -> list[str]:
    """检查阈值，返回告警文案列表（空列表表示正常）。"""
    metrics = collect_metrics(cache)
    alerts: list[str] = []

    if metrics["requests"] < MIN_SAMPLES_FOR_ALERT:
        return alerts  # 样本太少，不判断

    if metrics["error_rate"] > ERROR_RATE_THRESHOLD:
        alerts.append(
            f"[ALERT] 错误率 {metrics['error_rate']:.1%} 超过阈值 "
            f"{ERROR_RATE_THRESHOLD:.0%}（{metrics['errors']}/{metrics['requests']} 请求）"
        )

    if metrics["avg_latency_ms"] > LATENCY_THRESHOLD_MS:
        alerts.append(
            f"[ALERT] 平均耗时 {metrics['avg_latency_ms']:.0f}ms 超过阈值 "
            f"{LATENCY_THRESHOLD_MS}ms"
        )

    return alerts


def acquire_check_lock(cache, ttl_seconds: int = 240) -> bool:
    """多 worker 时只有一个进程执行告警检查。

    用 SET NX PX 一条命令抢锁，避免两个 worker 同时发告警。
    """
    if cache is None:
        return False
    try:
        return bool(cache.set("metrics:check_lock", "1", nx=True, ex=ttl_seconds))
    except Exception:  # noqa: BLE001
        return False
