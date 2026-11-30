from alembic import context
from sqlalchemy import create_engine

from app import biz_models, config, crm_models, doc_models, fin_models, hr_models, mgmt_models, models, ops_models, sec_models, site_models  # noqa: F401
from app.db import Base

target_metadata = Base.metadata


def run_migrations() -> None:
    url = config.DATABASE_URL
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=url.startswith("sqlite"),
        )
        with context.begin_transaction():
            context.run_migrations()


run_migrations()
