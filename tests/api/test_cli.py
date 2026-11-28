import json
from pathlib import Path

from dobar_quant import cli


def test_doctor_reports_actual_platform_without_engine_or_secret_reads(tmp_path, capsys):
    cli.main(["doctor", "--state-dir", str(tmp_path / "uncreated")])
    facts = json.loads(capsys.readouterr().out)
    assert facts["mode"] == "SIMULATED"
    assert facts["broker_credentials_required"] is False
    assert facts["disk_free_bytes"] > 0
    assert not (tmp_path / "uncreated").exists()
    if facts["os"] != "Darwin":
        assert facts["target_validation"] == "NOT_RUN"


def test_cli_replay_and_online_backup_use_actual_database(tmp_path, capsys):
    state = tmp_path / "run"
    cli.main(["replay", "--state-dir", str(state), "--bars", "101", "--events", "12"])
    result = json.loads(capsys.readouterr().out)
    assert result["events_advanced"] == 12
    assert result["replay"]["cursor"] == 12
    assert result["scope"] == "LOCAL_SIMULATOR"
    assert (state / "engine.sqlite").is_file()
    backup = tmp_path / "backup.sqlite"
    cli.main(["backup", "--state-dir", str(state), str(backup)])
    result = json.loads(capsys.readouterr().out)
    assert result["integrity_check"] == "ok"
    assert Path(result["path"]) == backup
