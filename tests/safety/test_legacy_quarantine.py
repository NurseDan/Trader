"""Legacy paths cannot regain network authority through a different import."""

import importlib
from pathlib import Path
import subprocess
import sys
import pytest


def test_legacy_imports_are_keyless_and_do_not_write(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TRADING_MODE", "live")
    monkeypatch.setenv("ALPACA_API_KEY", "fixture-not-a-key")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "fixture-not-a-secret")
    for name in [
        "src.utils.config",
        "src.utils.logger",
        "src.legacy_alpaca.client",
        "src.trading.live_trader",
    ]:
        importlib.reload(importlib.import_module(name))
    assert list(tmp_path.iterdir()) == []
    from src.utils.config import config

    assert config.alpaca.api_key is None
    assert config.trading.trading_mode == "SIMULATED"


def test_legacy_client_and_execution_fail_closed():
    from src.legacy_alpaca.client import AlpacaClient, LegacyExecutionDisabled
    from src.trading.live_trader import LiveTrader

    with pytest.raises(LegacyExecutionDisabled):
        AlpacaClient()
    trader = LiveTrader()
    assert trader.dry_run is True
    with pytest.raises(ValueError):
        LiveTrader(dry_run=False)
    for method in [trader.execute_trade, trader.run_trading_loop, trader.close_all_positions]:
        with pytest.raises(RuntimeError, match="LEGACY_EXECUTION_DISABLED"):
            method()


@pytest.mark.parametrize(
    "name,klass",
    [
        ("src.risk.risk_manager", "RiskManager"),
        ("src.backtesting.backtest_engine", "BacktestEngine"),
        ("src.strategy.ai_strategy", "AITradingStrategy"),
    ],
)
def test_retired_approval_and_backtest_cannot_report_false_results(name, klass):
    with pytest.raises(RuntimeError, match="LEGACY_COMPONENT_RETIRED"):
        getattr(importlib.import_module(name), klass)()


def test_official_alpaca_namespace_is_not_shadowed():
    import alpaca.trading.client

    assert "src/legacy_alpaca" not in alpaca.trading.client.__file__
    assert "site-packages/alpaca" in alpaca.trading.client.__file__


def test_legacy_script_help_does_not_boot_application():
    root = Path(__file__).resolve().parents[2]
    for name in ["quick_start.py", "screen_stocks.py"]:
        result = subprocess.run(
            [sys.executable, str(root / "scripts" / name), "--help"],
            cwd=root,
            text=True,
            capture_output=True,
            timeout=10,
        )
        assert result.returncode == 0 and "retired" in result.stdout
