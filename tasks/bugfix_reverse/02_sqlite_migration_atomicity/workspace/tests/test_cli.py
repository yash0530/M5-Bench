from migrakit.__main__ import main


def test_up_and_status(tmp_path, project_migrations, capsys):
    db = tmp_path / "cli.sqlite3"
    assert main(["up", str(db), str(project_migrations)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "applied 5"
    assert main(["up", str(db), str(project_migrations)]) == 0
    assert capsys.readouterr().out == "up to date\n"
    assert main(["status", str(db), str(project_migrations)]) == 0
    assert "applied" in capsys.readouterr().out


def test_failure_exit_code(tmp_path, make_migrations, capsys):
    d = make_migrations({"0001_bad.sql": "CREATE TABLE (;"})
    assert main(["up", str(tmp_path / "x.sqlite3"), str(d)]) == 1
    assert "migration 1 (bad) failed" in capsys.readouterr().err
