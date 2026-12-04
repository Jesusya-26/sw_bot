"""Observability config is defined here."""

from dataclasses import dataclass, field
from typing import Literal

LoggingLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
StderrFormat = Literal["console", "json"]


@dataclass
class ExporterConfig:
    """Configure the destination, minimum level and TLS mode for exported logs."""

    endpoint: str
    level: LoggingLevel = "INFO"
    tls_insecure: bool = False


@dataclass
class FileLogger:
    """Describe a JSON log file and its minimum accepted severity."""

    filename: str
    level: LoggingLevel


@dataclass
class LoggingConfig:
    """Describe enabled logging destinations and their filtering thresholds."""

    root_logger_level: LoggingLevel = "INFO"
    stderr_level: LoggingLevel | None = None
    exporter: ExporterConfig | None = None
    files: list[FileLogger] = field(default_factory=list)
    stderr_format: StderrFormat = "console"

    def __post_init__(self):
        """Convert YAML file sink mappings into typed logger settings."""
        self.files = [FileLogger(**sink) if isinstance(sink, dict) else sink for sink in self.files]
        if self.stderr_format not in ("console", "json"):
            raise ValueError("logging.stderr_format must be console or json")


@dataclass
class PrometheusConfig:
    """Bind the metrics endpoint to a configured host and port."""

    host: str
    port: int


@dataclass
class JaegerConfig:
    """Configure the OTLP/HTTP trace destination and root-span sample ratio."""

    endpoint: str
    sample_ratio: float = 1.0

    def __post_init__(self):
        """Reject ratios outside the probability range before opening listeners."""
        if not isinstance(self.sample_ratio, (int, float)) or not 0 <= self.sample_ratio <= 1:
            raise ValueError("jaeger.sample_ratio must be between 0 and 1")


@dataclass
class ObservabilityConfig:
    """Group logging with optional metrics and distributed tracing."""

    logging: LoggingConfig
    prometheus: PrometheusConfig | None = None
    jaeger: JaegerConfig | None = None
