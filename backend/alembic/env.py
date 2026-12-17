from alembic import context

from app import models  # noqa: F401
from app.db import Base, get_engine

with get_engine().connect() as conn:
    context.configure(connection=conn, target_metadata=Base.metadata, render_as_batch=conn.dialect.name == "sqlite", compare_type=True)
    with context.begin_transaction():
        context.run_migrations()
    conn.commit()
