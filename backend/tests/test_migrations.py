from sqlalchemy import create_engine, inspect, text

from app import migrations as M


def test_runs_each_step_once_and_records_it(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    calls = []
    steps = [(1, "base", lambda c: None), (2, "two", lambda c: calls.append(2))]
    assert M.run(engine, steps) == [1, 2]
    assert M.run(engine, steps) == []
    assert calls == [2]
    with engine.connect() as c:
        assert [v for (v,) in c.execute(text("SELECT version FROM schema_version ORDER BY version"))] == [1, 2]
    assert "login_failures" in inspect(engine).get_table_names()


def test_add_column_upgrades_old_table_and_is_idempotent(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'old.db').as_posix()}")
    with engine.begin() as c:  # a table as an older release created it
        c.execute(text("CREATE TABLE people (id INTEGER PRIMARY KEY, name VARCHAR(100))"))
        c.execute(text("INSERT INTO people (name) VALUES ('A')"))
    step = (99, "people.work_location", lambda conn: M.add_column(
        conn, "people", "work_location", "VARCHAR(10) NOT NULL DEFAULT 'outside'"))
    M.run(engine, M.MIGRATIONS + [step])
    with engine.begin() as c:
        M.add_column(c, "people", "work_location", "VARCHAR(10)")  # already there: no error
        assert c.execute(text("SELECT work_location FROM people")).scalar() == "outside"
