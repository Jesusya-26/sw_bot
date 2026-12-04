#!/bin/sh
set -eu

base=http://opensearch:9200

# Install policies for future indices only, keeping any operator-edited policies.
policy() {
    url="$base/_plugins/_ism/policies/$1"
    status=$(curl -sS --retry 5 --connect-timeout 4 --max-time 15 -o /dev/null -w '%{http_code}' "$url")
    case "$status" in
        200) return ;;
        404) ;;
        *) printf 'Could not read OpenSearch policy %s (HTTP %s)\n' "$1" "$status" >&2; return 1 ;;
    esac
    curl -fsS --retry 5 --connect-timeout 4 --max-time 15 -X PUT -H 'Content-Type: application/json' \
        --data-binary "@/etc/telemetry/$1.json" "$url" >/dev/null
}

curl -fsS --retry 5 --connect-timeout 4 --max-time 15 -X PUT -H 'Content-Type: application/json' \
    --data-binary @/etc/telemetry/log-template.json "$base/_index_template/sw-otel-logs" >/dev/null
policy sw-logs-retention
policy sw-traces-retention
printf 'Telemetry index template and retention policies are ready.\n'
