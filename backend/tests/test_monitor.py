"""监控模块的单元测试。

用 fakeredis，不依赖真实 Redis。
重点验证：
  · 计数按分钟分桶、累加正确
  · 错误率 / 平均耗时算得对
  · 样本太少不告警（避免刚启动误报）
  · 告警阈值边界
  · Redis 不可用时不抛异常（监控不能拖垮业务）
"""
import pytest

from monitor import (
    ERROR_RATE_THRESHOLD,
    LATENCY_THRESHOLD_MS,
    MIN_SAMPLES_FOR_ALERT,
    acquire_check_lock,
    check_alerts,
    collect_metrics,
    record_request,
)

fakeredis = pytest.importorskip("fakeredis")


@pytest.fixture
def cache():
    client = fakeredis.FakeRedis(decode_responses=True)
    yield client
    client.flushall()


# ── 记录与汇总 ────────────────────────────────────────

def test_empty_metrics(cache):
    """没有任何请求时，所有指标都是 0。"""
    m = collect_metrics(cache)
    assert m["requests"] == 0
    assert m["errors"] == 0
    assert m["error_rate"] == 0.0
    assert m["avg_latency_ms"] == 0.0


def test_records_requests_and_latency(cache):
    """三次请求，总耗时 300ms，平均 100ms。"""
    for elapsed in (100, 100, 100):
        record_request(cache, "/api/analyze", 200, elapsed)

    m = collect_metrics(cache)
    assert m["requests"] == 3
    assert m["errors"] == 0
    assert m["avg_latency_ms"] == 100.0


def test_counts_5xx_as_errors(cache):
    """只有 5xx 算错误，4xx 不算（4xx 是客户端的问题）。"""
    record_request(cache, "/api/analyze", 200, 10)
    record_request(cache, "/api/analyze", 404, 10)
    record_request(cache, "/api/analyze", 500, 10)

    m = collect_metrics(cache)
    assert m["requests"] == 3
    assert m["errors"] == 1
    assert m["error_rate"] == pytest.approx(1 / 3, rel=1e-3)


# ── 告警 ──────────────────────────────────────────────

def test_no_alert_when_sample_too_small(cache):
    """样本少于 MIN_SAMPLES_FOR_ALERT 时不告警——防止刚启动就误报。"""
    for _ in range(MIN_SAMPLES_FOR_ALERT - 1):
        record_request(cache, "/api/analyze", 500, 5000)

    assert check_alerts(cache) == []


def test_alert_on_high_error_rate(cache):
    """错误率超过阈值要告警。"""
    # 20 个请求里 5 个错误 = 25% > 5%
    for _ in range(MIN_SAMPLES_FOR_ALERT - 5):
        record_request(cache, "/api/analyze", 200, 10)
    for _ in range(5):
        record_request(cache, "/api/analyze", 500, 10)

    alerts = check_alerts(cache)
    assert len(alerts) == 1
    assert "错误率" in alerts[0]


def test_alert_on_high_latency(cache):
    """平均耗时超过阈值要告警。"""
    for _ in range(MIN_SAMPLES_FOR_ALERT):
        record_request(cache, "/api/analyze", 200, LATENCY_THRESHOLD_MS + 500)

    alerts = check_alerts(cache)
    assert len(alerts) == 1
    assert "平均耗时" in alerts[0]


def test_no_alert_when_healthy(cache):
    """正常情况不告警。"""
    for _ in range(MIN_SAMPLES_FOR_ALERT * 2):
        record_request(cache, "/api/analyze", 200, 50)

    assert check_alerts(cache) == []


def test_both_alerts_can_fire_together(cache):
    """错误率和耗时同时超阈值，应该两条告警。"""
    for _ in range(MIN_SAMPLES_FOR_ALERT):
        record_request(cache, "/api/analyze", 500, LATENCY_THRESHOLD_MS + 500)

    alerts = check_alerts(cache)
    assert len(alerts) == 2


# ── 容错：监控不能拖垮业务 ──────────────────────────────

class _BrokenCache:
    """模拟 Redis 不可用。"""

    def pipeline(self):
        raise ConnectionError("redis down")

    def get(self, *args, **kwargs):
        raise ConnectionError("redis down")

    def set(self, *args, **kwargs):
        raise ConnectionError("redis down")


def test_record_request_swallows_errors():
    """Redis 挂了，record_request 不能抛异常——否则业务请求全挂。"""
    record_request(_BrokenCache(), "/api/analyze", 200, 10)  # 不应抛异常


def test_collect_metrics_returns_empty_on_error():
    """Redis 挂了，返回空指标而不是崩溃。"""
    m = collect_metrics(_BrokenCache())
    assert m["requests"] == 0


def test_acquire_lock_false_on_error():
    """抢锁失败（Redis 不可用）时返回 False，不抛异常。"""
    assert acquire_check_lock(_BrokenCache()) is False


# ── 分布式锁 ──────────────────────────────────────────

def test_lock_only_first_caller_wins(cache):
    """第一个抢到锁的返回 True，第二次返回 False。"""
    assert acquire_check_lock(cache, ttl_seconds=60) is True
    assert acquire_check_lock(cache, ttl_seconds=60) is False
