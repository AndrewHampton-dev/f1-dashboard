from sqlalchemy import text

from backend.database import engine

engine.echo = False  # database.py turns SQL logging on; keep this output readable

with engine.connect() as conn:
    print("database / schema:", tuple(conn.execute(text("select current_database(), current_schema()")).one()))

    print("\ntables:")
    for schema, table in conn.execute(text(
            "select table_schema, table_name from information_schema.tables "
            "where table_schema not in ('pg_catalog', 'information_schema') order by 1, 2")):
        print(f"  {schema}.{table}")

    print("\nfact_session_result columns:")
    for name, nullable in conn.execute(text(
            "select column_name, is_nullable from information_schema.columns "
            "where table_name = 'fact_session_result' order by ordinal_position")):
        print(f"  {name:20} nullable={nullable}")

    print("\n2026 result rows:")
    try:
        row = conn.execute(text(
            "select count(*) as result_rows, count(r.team_id) as with_team_id "
            "from fact_session_result r join dim_races ra on ra.id = r.race_id "
            "where ra.season = 2026")).one()
        print(" ", dict(row._mapping))
    except Exception as exc:
        print("  query failed:", str(exc).splitlines()[0])
