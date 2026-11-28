"""Retired broker wrapper. No SDK imports, credentials or external side effects.

The former src/alpaca directory shadowed the official alpaca-py distribution.
All broker operations now belong to dobar_quant.brokers through the engine.
"""

class LegacyExecutionDisabled(RuntimeError):
    pass


class AlpacaClient:
    def __init__(self, *args, **kwargs):
        raise LegacyExecutionDisabled(
            "LEGACY_BROKER_DISABLED: use the guarded Dobar Quant paper adapter; "
            "default execution is offline simulation."
        )
