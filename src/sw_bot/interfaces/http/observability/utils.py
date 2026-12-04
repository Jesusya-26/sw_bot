"""Bound the HTTP dimensions to declared methods and route templates."""

import re
from collections import defaultdict

import fastapi
from starlette.requests import Request

METHODS = frozenset({"CONNECT", "DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT", "TRACE"})


def request_method(request: Request) -> str:
    """Keep arbitrary client-supplied verbs out of logs, traces and metric series."""
    method = request.method.upper()
    return method if method in METHODS else "_OTHER"


class URLsMapper:
    """Helper to change URL from given regex pattern to the given static value.

    For example, with map {"GET": {"/api/debug/.*": "/api/debug/*"}} all GET-requests with URL
    starting with "/api/debug/" will be placed in the path "/api/debug/*" in metrics.
    """

    def __init__(self, urls_map: dict[str, dict[str, str]] | None = None):
        """Initialize the labels used when filtering or recording HTTP telemetry."""
        self._map: dict[str, dict[re.Pattern, str]] = defaultdict(dict)
        """[method -> [pattern -> mapped_to]]"""

        if urls_map is not None:
            for method, patterns in urls_map.items():
                for pattern, value in patterns.items():
                    self.add(method, pattern, value)

    def add(self, method: str, pattern: str, mapped_to: str) -> None:
        """Add entry to the map. If pattern compilation is failed, ValueError is raised."""
        regexp = re.compile(pattern)
        self._map[method.upper()][regexp] = mapped_to

    def add_routes(self, routes: list[fastapi.routing.APIRoute]) -> None:
        """Add full route regexes to the map."""
        for route in routes:
            if not hasattr(route, "path_regex") or not getattr(route, "methods", None):
                continue
            for method in route.methods:
                self._map[method.upper()][route.path_regex] = route.path_format

    def map(self, method: str, url: str) -> str:
        """Map a path to a fixed template or to a single bucket for unknown routes."""
        for regexp, mapped_to in self._map.get(method.upper(), {}).items():
            if regexp.match(url) is not None:
                return mapped_to
        return "unmatched"
