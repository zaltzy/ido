"""End-to-end smoke test of both command-line programs."""
import io

from ido import cli, family_cli

PW = "correct horse battery"


def run(capsys, *args):
    code = cli.main(list(args))
    out = capsys.readouterr()
    assert code == 0, out.err
    return out.out


def test_owner_and_family_cli_end_to_end(tmp_path, monkeypatch, capsys):
    vault = str(tmp_path / "v")
    monkeypatch.setenv("IDO_PASSPHRASE", PW)
    monkeypatch.setenv("IDO_NEW_PASSPHRASE", PW)
    V = ("--vault", vault)
    run(capsys, *V, "init", "--name", "Ido Example", "--birth", "1980-03-14", "--preferred", "Ido")
    run(capsys, *V, "person", "add", "Noa", "--relation", "child", "--birth", "2005-09-10", "--child")
    run(capsys, *V, "principal", "add", "Noa", "--person", "Noa", "--birth", "2005-09-10")
    run(capsys, *V, "memory", "add", "--title", "Fishing with my father",
        "--body", "Every Friday my father took me fishing at the old pier in Akko.",
        "--date-text", "the 1980s", "--date", "1988-01-01", "--theme", "parents_and_family_history")
    run(capsys, *V, "journal", "Today Noa beat me at chess, fair and square.", "--theme", "fatherhood")
    run(capsys, *V, "trait", "add", "phrase", "Yalla, let's not make a drama out of it.")
    run(capsys, *V, "snapshot", "take")
    assert "intact" in run(capsys, *V, "snapshot", "verify")
    assert "not a measure of a person" in run(capsys, *V, "coverage")
    assert "Fishing with my father" in run(capsys, *V, "chronicle")
    assert "Yalla" in run(capsys, *V, "persona", "--prompt")
    assert "new cases" in run(capsys, *V, "eval", "generate")
    out = run(capsys, *V, "eval", "run")
    assert "FAIL" not in out
    run(capsys, *V, "export", str(tmp_path / "archive"))
    assert "intact" in run(capsys, "verify-archive", str(tmp_path / "archive"))
    out = run(capsys, *V, "backup", str(tmp_path / "b.idobak"), "--shares", "3", "--threshold", "2")
    shares = [l for l in out.splitlines() if l.startswith("ido-share1-")]
    assert len(shares) == 3
    monkeypatch.delenv("IDO_PASSPHRASE")
    assert "restored" in run(capsys, "restore", str(tmp_path / "b.idobak"), str(tmp_path / "r"),
                             "--share", shares[0], "--share", shares[1])
    monkeypatch.setenv("IDO_PASSPHRASE", PW)
    assert "intact" in run(capsys, *V, "audit")

    monkeypatch.setattr("sys.stdin", io.StringIO("Tell me about fishing with your father\n/stop\n"))
    code = family_cli.main(["--vault", vault, "--as", "Noa", "talk"])
    out = capsys.readouterr().out
    assert code == 0
    assert "AI representation" in out and "old pier in Akko" in out and "Ido said" in out
