"""Command line helper.

    python -m backend.manage init          create the database (if missing), extension and tables
    python -m backend.manage seed [--reset]
    python -m backend.manage schema        write database/schema.sql from the models
    python -m backend.manage run           start the server on http://localhost:8000
"""
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from .config import ROOT, settings


def ensure_database() -> None:
    url = make_url(settings.DATABASE_URL)
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": url.database})
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{url.database}" ENCODING \'UTF8\' TEMPLATE template0'))
            print(f"Created database {url.database}")
        else:
            print(f"Database {url.database} already exists")
    admin.dispose()


def export_schema() -> None:
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateIndex, CreateTable

    from .models import Base

    dialect = postgresql.dialect()
    parts = ["-- MovieDay schema (generated from backend/models.py by `python -m backend.manage schema`)", "CREATE EXTENSION IF NOT EXISTS btree_gist;", ""]
    for table in Base.metadata.sorted_tables:
        parts.append(str(CreateTable(table).compile(dialect=dialect)).strip() + ";")
        for index in sorted(table.indexes, key=lambda i: i.name):
            parts.append(str(CreateIndex(index).compile(dialect=dialect)).strip() + ";")
        parts.append("")
    out = ROOT / "database" / "schema.sql"
    out.write_text("\n".join(parts), encoding="utf-8")
    print(f"Wrote {out}")


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
    if cmd == "init":
        ensure_database()
        from .database import engine
        from .models import Base

        Base.metadata.create_all(engine)
        print("Tables ready.")
    elif cmd == "seed":
        ensure_database()
        from .seed import seed

        print(seed(reset="--reset" in sys.argv))
    elif cmd == "schema":
        export_schema()
    elif cmd == "run":
        import uvicorn

        ensure_database()
        uvicorn.run("backend.main:app", host="127.0.0.1", port=8000)
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
