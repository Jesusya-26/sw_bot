"""Construct document storage without performing network I/O."""

import urllib3
from minio import Minio

from sw_bot.config import MinioConfig
from sw_bot.integrations.files.export_cache import MinioExportCache
from sw_bot.integrations.files.minio import MinioDocumentStore


def create_document_store(config: MinioConfig) -> MinioDocumentStore:
    """Use the same private bucket and credentials in workers, HTTP, and local maintenance commands."""
    return MinioDocumentStore(
        endpoint=config.endpoint,
        access_key=config.access_key.get_secret_value(),
        secret_key=config.secret_key.get_secret_value(),
        bucket=config.bucket,
        secure=config.secure,
        region=config.region,
        prefix=config.prefix,
        connect_timeout=config.connect_timeout,
        read_timeout=config.read_timeout,
    )


def create_export_cache(config: MinioConfig) -> MinioExportCache:
    """Give generated files a separate namespace with their own owned connection pool."""
    pool = urllib3.PoolManager(
        timeout=urllib3.Timeout(connect=config.connect_timeout, read=config.read_timeout),
        retries=urllib3.Retry(total=2, backoff_factor=0.2, status_forcelist=(500, 502, 503, 504)),
        cert_reqs="CERT_REQUIRED",
    )
    client = Minio(
        config.endpoint,
        access_key=config.access_key.get_secret_value(),
        secret_key=config.secret_key.get_secret_value(),
        secure=config.secure,
        region=config.region,
        http_client=pool,
    )
    return MinioExportCache(client=client, bucket=config.bucket, http_pool=pool)
