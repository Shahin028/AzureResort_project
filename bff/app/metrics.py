"""Prometheus metrics matching infra/alerts/hotel_alerts.yml and Grafana panels."""

from prometheus_client import Counter, Gauge, Histogram

# Request latency histogram (matches `http_request_duration_seconds_bucket` alert rule)
HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "http_request_duration_seconds",
    "BFF HTTP request duration in seconds",
    ["method", "path", "status_code"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

# Redis cache hit/miss counters (matches Grafana cache hit rate panel)
CACHE_HITS_TOTAL = Counter(
    "hotel_cache_hits_total",
    "Total Redis cache hits",
    ["namespace"],
)

CACHE_MISSES_TOTAL = Counter(
    "hotel_cache_misses_total",
    "Total Redis cache misses",
    ["namespace"],
)

# SLA & live operational gauges (matches Alertmanager rules in hotel_alerts.yml)
SERVICE_REQUEST_OLDEST_UNASSIGNED_SECONDS = Gauge(
    "hotel_service_request_oldest_unassigned_seconds",
    "Age in seconds of the oldest OPEN/unassigned service request",
)

SERVICE_UNASSIGNED_THRESHOLD_MINUTES = Gauge(
    "hotel_service_unassigned_threshold_minutes",
    "Configured unassigned service request SLA threshold in minutes",
)

ORDER_OLDEST_UNACCEPTED_SECONDS = Gauge(
    "hotel_order_oldest_unaccepted_seconds",
    "Age in seconds of the oldest PLACED dining order awaiting kitchen acceptance",
)

ORDER_UNACCEPTED_THRESHOLD_MINUTES = Gauge(
    "hotel_order_unaccepted_threshold_minutes",
    "Configured unaccepted dining order SLA threshold in minutes",
)

POOL_OCCUPANCY_RATIO = Gauge(
    "hotel_pool_occupancy_ratio",
    "Current swimming pool occupancy ratio (0.0 to 1.0)",
)
