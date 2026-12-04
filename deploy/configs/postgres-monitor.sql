\getenv monitor_password PG_MONITOR_PASSWORD

DO $guard$
BEGIN
    IF current_user = 'sw_metrics' OR EXISTS (
        SELECT FROM pg_roles WHERE rolname = 'sw_metrics'
          AND (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls)
    ) THEN
        RAISE EXCEPTION 'sw_metrics is reserved for the read-only Prometheus login';
    END IF;
END
$guard$;

SELECT 'CREATE ROLE sw_metrics LOGIN'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'sw_metrics') \gexec

ALTER ROLE sw_metrics WITH LOGIN PASSWORD :'monitor_password';
GRANT pg_monitor TO sw_metrics;
SELECT format('GRANT CONNECT ON DATABASE %I TO sw_metrics', current_database()) \gexec
