from alembic import context
from sqlalchemy import create_engine, pool

from jobsearch.config import settings
from jobsearch.db.schema import metadata


def run_migrations(connection):
    context.configure(
        connection=connection,
        target_metadata=metadata,
        compare_type=True,
        user_module_prefix="pgvector.sqlalchemy.",
        version_table_schema=context.config.attributes.get("version_table_schema"),
    )
    with context.begin_transaction():
        if connection.dialect.name == "postgresql":
            connection.exec_driver_sql("SELECT pg_advisory_xact_lock(714221)")
            # Extensions have no model/autogeneration equivalent; vector is required by the schema.
            connection.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector")
        context.run_migrations()


url = settings().database_url.replace("postgresql://", "postgresql+psycopg://", 1)
if context.is_offline_mode():
    context.configure(url=url, literal_binds=True, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
elif context.config.attributes.get("connection") is not None:
    run_migrations(context.config.attributes["connection"])
else:
    with create_engine(url, poolclass=pool.NullPool, hide_parameters=True).connect() as connection:
        run_migrations(connection)
