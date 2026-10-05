import time
from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST


class MetricsTracker:
    def __init__(self, service_name: str = "sample-service", registry: CollectorRegistry | None = None):
        self.service_name = service_name
        self.registry = registry if registry is not None else CollectorRegistry()

        self.requests_total = Counter(
            "http_requests_total",
            "Total count of HTTP requests",
            ["service", "status"],
            registry=self.registry,
        )
        self.request_duration = Histogram(
            "http_request_duration_seconds",
            "HTTP request latency histogram in seconds",
            ["service", "status"],
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
            registry=self.registry,
        )

    def record_request(self, status: int, duration: float) -> None:
        status_str = str(status)
        self.requests_total.labels(service=self.service_name, status=status_str).inc()
        self.request_duration.labels(service=self.service_name, status=status_str).observe(duration)

    def generate_metrics_response(self) -> bytes:
        return generate_latest(self.registry)

    @property
    def content_type(self) -> str:
        return CONTENT_TYPE_LATEST
