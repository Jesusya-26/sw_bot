#!/bin/sh
set -eu
umask 077

if [ "$MINIO_ROOT_USER" = "$MINIO_ACCESS_KEY" ]; then
    echo 'The application account must differ from the MinIO root account.' >&2
    exit 1
fi

mc --config-dir /tmp/mc alias set local http://minio:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null
mc --config-dir /tmp/mc mb --ignore-existing local/shinobi-dossiers >/dev/null
# Anonymous access is explicitly disabled even when provisioning an existing bucket.
mc --config-dir /tmp/mc anonymous set none local/shinobi-dossiers >/dev/null
mc --config-dir /tmp/mc admin user add local "$MINIO_ACCESS_KEY" "$MINIO_SECRET_KEY" >/dev/null
# Recreate the named policy on every run so existing application accounts receive updates.
mc --config-dir /tmp/mc admin policy create local shinobi-documents /opt/minio/application-policy.json >/dev/null
mc --config-dir /tmp/mc admin policy attach local shinobi-documents --user "$MINIO_ACCESS_KEY" >/dev/null
echo 'Private dossier storage is ready.'
