"""Open Telemetry agent initialization is defined here"""

import platform
from functools import cache

from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.exporter.prometheus import PrometheusMetricReader
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.resources import SERVICE_INSTANCE_ID, SERVICE_NAME, SERVICE_VERSION, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

from .config import JaegerConfig, PrometheusConfig
from .metrics_server import PrometheusServer


@cache
def get_resource(service_name: str, service_version: str) -> Resource:
    """Reuse process identity metadata across metric, trace and log providers."""
    return Resource.create(
        attributes={SERVICE_NAME: service_name, SERVICE_VERSION: service_version, SERVICE_INSTANCE_ID: platform.node()}
    )


class OpenTelemetryAgent:  # pylint: disable=too-few-public-methods
    """Own the optional metrics listener and tracing providers for one application runtime."""

    def __init__(
        self,
        service_name: str,
        service_version: str,
        prometheus_config: PrometheusConfig | None,
        jaeger_config: JaegerConfig | None,
    ):
        """Start only configured telemetry services and close acquired resources on partial startup failure."""
        self._resource = get_resource(service_name=service_name, service_version=service_version)
        self._prometheus: PrometheusServer | None = None
        self._span_exporter: OTLPSpanExporter | None = None
        self._meter_provider: MeterProvider | None = None
        self._tracer_provider: TracerProvider | None = None

        try:
            if prometheus_config is not None:
                reader = PrometheusMetricReader()
                self._meter_provider = MeterProvider(resource=self._resource, metric_readers=[reader])
                self._prometheus = PrometheusServer(port=prometheus_config.port, host=prometheus_config.host)
                metrics.set_meter_provider(self._meter_provider)

            if jaeger_config is not None:
                self._span_exporter = OTLPSpanExporter(endpoint=jaeger_config.endpoint)
                self._tracer_provider = TracerProvider(
                    resource=self._resource,
                    sampler=ParentBased(TraceIdRatioBased(jaeger_config.sample_ratio)),
                    shutdown_on_exit=False,
                )
                processor = BatchSpanProcessor(span_exporter=self._span_exporter)
                self._tracer_provider.add_span_processor(processor)
                trace.set_tracer_provider(self._tracer_provider)
        except BaseException:
            self.shutdown()
            raise

    def shutdown(self) -> None:
        """Stop metrics and tracing services if they were started."""
        if self._prometheus is not None:
            self._prometheus.shutdown()
            self._prometheus = None
        if self._tracer_provider is not None:
            self._tracer_provider.shutdown()
            self._tracer_provider = None
            self._span_exporter = None
        elif self._span_exporter is not None:
            self._span_exporter.shutdown()
            self._span_exporter = None
        if self._meter_provider is not None:
            self._meter_provider.shutdown()
            self._meter_provider = None
