# Deploying Shinobi Way

Use Docker Engine with Compose on Linux. OpenSearch requires `vm.max_map_count` of at least `262144` on the host. [OpenSearch prerequisites](https://docs.opensearch.org/latest/install-and-configure/install-opensearch/docker/)

Run the deployment commands from `deploy/`. Copy [`.env.example`](.env.example) to `.env` and fill in the passwords and Telegram token before validating and starting the stack.

```shell
make validate
make up
```

The API, bot and migration job use the same application image. The API and bot wait for migrations, MinIO provisioning and log directory setup. To run migrations manually after building the image, use `docker compose run --rm migrator`. Check the startup state with `docker compose ps -a` and the migration output with `docker compose logs --tail=100 migrator`.

Keep the existing `data/postgres` directory and the MinIO volume when upgrading. `POSTGRES_USER`, `POSTGRES_DB` and `POSTGRES_PASSWORD` must match the existing database. Updating the environment does not change an initialized PostgreSQL role or database. The separate `POSTGRES_EXPORTER_PASSWORD` belongs to the `sw_metrics` login with `pg_monitor` privileges. Grafana's admin credentials are applied on first initialization.

The default Compose project is `sw-bot`. When upgrading from the former default `sw-api`, stop the old project before starting the new one against the same PostgreSQL directory. Set `MINIO_DATA_VOLUME` to the existing volume name, normally `sw-api_minio-data`. To carry over queued telemetry, set `OTEL_QUEUE_VOLUME` to the previous queue volume, normally `sw-api_otel-queue`.

The API binds to port 8080 inside Compose. Publish the Mini App through an HTTPS reverse proxy. Set `API_BIND` if the proxy needs a different host address. Configure the actual trusted proxy addresses in [configs/api.yaml](configs/api.yaml) before relying on forwarded client information. The API uses the Mini App's same-origin requests by default.

## Operations

Grafana is available at [localhost:3000](http://127.0.0.1:3000). Provisioning creates dashboards for Linux, PostgreSQL, MinIO, API and Mini App, Telegram bot, and the telemetry pipeline. Prometheus and Jaeger default to loopback ports 9090 and 16686. On the `shinobi.jesusya.org` host, Nginx exposes Grafana at `/grafana/` and Prometheus at `/prometheus/` over HTTPS with HTTP Basic authentication; Grafana also requires its own login. The Nginx location rules are in [nginx.monitoring.locations](nginx.monitoring.locations). The PostgreSQL, MinIO, telemetry ingest, and OpenSearch ports stay inside Compose. MinIO's unauthenticated metrics endpoint is reachable on the container network. Keep the MinIO service port internal or restrict that endpoint at your proxy.

Prometheus scrapes the API, bot, Linux host, PostgreSQL, MinIO and telemetry components. The Linux dashboard shows the machine running Docker Engine, which is the Linux VM under Docker Desktop. Prometheus retains up to 30 days or 8 GB, whichever limit is reached first. [Scrape configuration](configs/prometheus.yml)

Docker keeps up to five 20 MB console log segments per container. Check them with `docker compose logs --tail=100 api bot otel`. The API and bot also write JSON lines to `deploy/logs`. On the Linux host, change both paths in [the logrotate configuration](configs/logrotate/shinobi-way.conf) if the checkout is outside `/opt/shinobi-way`, then install the configuration:

```shell
sudo install -m 0644 configs/logrotate/shinobi-way.conf /etc/logrotate.d/shinobi-way
sudo logrotate --debug /etc/logrotate.d/shinobi-way
```

The host logrotate timer evaluates the daily rule and the 20 MB threshold when it runs. It keeps 14 rotated files. Application writers reopen renamed files automatically, so the rotation rule can create new files with UID/GID 1500.

Collector ingests application logs and traces over OTLP. It forwards logs to the `otel-logs-sw-*` indices in OpenSearch and traces to Jaeger. Search traces by service in Grafana Explore or Jaeger. To check that log indices are receiving documents:

```shell
docker compose exec opensearch curl -fsS 'http://localhost:9200/_cat/indices/otel-logs-sw-*?v'
```

OpenSearch index policies remove newly managed log and trace indices after 30 and 14 days respectively. Existing indices are left under their current policy. If the single-node cluster has exhausted shards before deployment, check its existing replicas and retention before restarting ingestion. The Collector stores bounded export queues in the `otel-queue` volume to handle temporary backend outages. Its own metrics and its OTLP metrics endpoint are scraped separately.

Local configuration, migrations and tests are covered in the [development guide](../docs/development.md).

## Telegram world atlas

The atlas is enabled by default. To disable it, set `WORLD_MAP_ENABLED=0` for the API and bot. Set `DOSSIER_EDITOR_URL` for the bot to the HTTPS dossier editor URL on the same host that serves `/app/map`. Give the API and bot the same `TELEGRAM_BOT_TOKEN` so the API can verify signed sessions for village plans. For the local Compose stack, the `editor` profile serves the Mini App through port `58080`. Route the public HTTPS host to that port in the test environment and use a separate Telegram test bot.

Verify that the public `/app/map` page and the `/map` command in a private chat open the atlas without registration or SHINOBIPASS. With SHINOBIPASS and an active character, also verify entry to the character's own village. To disable the 3D toggle, set `WORLD_MAP_3D_ENABLED=0` on the API and recreate that service. The textured atlas remains available.

Generate a release from an approved export using the project environment from the repo root.

```shell
poetry run python -m sw_bot.interfaces.cli.world_map "path/to/editor-export.json"
poetry run python -m sw_bot.interfaces.cli.world_map "path/to/editor-export.json" --check
```

Review `src/sw_bot/modules/world_map/data/release.json` and its referenced files under `data/villages/`. Publish them together in the API image. Keep the editor export out of the web assets. The atlas uses the existing database schema.
