# Community distributions are source-only. Keep both official revisions reproducible.
FROM golang:1.27.2-bookworm AS server-build
RUN CGO_ENABLED=0 GOBIN=/out go install github.com/minio/minio@7aac2a2c5b7c882e68c1ce017d8256be2feea27f

FROM golang:1.27.2-bookworm AS client-build
RUN CGO_ENABLED=0 GOBIN=/out go install github.com/minio/mc@77f82e18b5401a65958f1619df6ebb994634bd88

FROM debian:bookworm-slim AS runtime
RUN apt-get update && apt-get install --no-install-recommends -y ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir /data && chown 10001:10001 /data
ENV HOME=/tmp
USER 10001:10001

FROM runtime AS server
LABEL org.opencontainers.image.source="https://github.com/minio/minio" \
      org.opencontainers.image.revision="7aac2a2c5b7c882e68c1ce017d8256be2feea27f" \
      org.opencontainers.image.licenses="AGPL-3.0-only"
COPY --from=server-build /out/minio /usr/local/bin/minio
EXPOSE 9000 9001
ENTRYPOINT ["minio"]
CMD ["server", "/data", "--console-address", ":9001"]

FROM runtime AS provisioner
COPY --from=client-build /out/mc /usr/local/bin/mc
COPY provision.sh /opt/minio/provision.sh
COPY application-policy.json /opt/minio/application-policy.json
ENTRYPOINT ["/bin/sh", "/opt/minio/provision.sh"]
