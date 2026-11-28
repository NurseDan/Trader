"""Retired hourly executor. Kept as an explicit fail-closed compatibility boundary."""

class LiveTrader:
    def __init__(self, *args, dry_run=True, **kwargs):
        self.dry_run = True
        if dry_run is not True:
            raise ValueError("LEGACY_EXECUTION_DISABLED: live submission is unavailable")

    def _disabled(self, *args, **kwargs):
        raise RuntimeError("LEGACY_EXECUTION_DISABLED: use dobar_quant.engine.Engine")

    execute_trade = _disabled
    process_signal = _disabled
    run = _disabled
    run_trading_loop = _disabled
    check_stop_losses = _disabled
    close_all_positions = _disabled
    get_status = _disabled
