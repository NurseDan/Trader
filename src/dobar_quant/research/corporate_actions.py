"""Explicit research adjustment math; adjusted bars cannot become order prices."""
from decimal import Decimal

from dobar_quant.data import DataError, utc, validate_bar
from dobar_quant.data.bars import decimal
from .snapshots import digest


def split_adjust_history(bars, *, ratio: str, effective_at: str,
                         available_at: str, as_of: str, source: str):
    factor = decimal(ratio)
    if not source or utc(as_of) < utc(available_at) or utc(as_of) < utc(effective_at):
        raise DataError("ACTION_NOT_AVAILABLE", "Research action is not observable/effective")
    result = []
    identity = digest({"ratio": ratio, "effective_at": effective_at,
                       "available_at": available_at, "source": source})
    for original in bars:
        value = validate_bar(original)
        if value["adjustment"] != "RAW":
            raise DataError("ALREADY_ADJUSTED", "Do not silently compound research adjustments")
        if utc(value["end"]) <= utc(effective_at):
            adjusted_volume = Decimal(value["volume"]) * factor
            if adjusted_volume != adjusted_volume.to_integral_value():
                raise DataError("FRACTIONAL_ADJUSTED_VOLUME", "Snapshot schema requires explicit integer volume")
            for key in ("open", "high", "low", "close"):
                value[key] = str(decimal(value[key]) / factor)
            value["volume"] = int(adjusted_volume)
        value.update(adjustment="SPLIT", revision_id=identity,
                     snapshot_id=digest({"prior_snapshot": value['snapshot_id'], "action": identity}),
                     adjustment_source=source, adjustment_available_at=available_at)
        result.append(value)
    return result


def dividend_total_return(previous_close: str, close: str, cash_dividend: str) -> str:
    previous, current = decimal(previous_close), decimal(close)
    dividend = decimal(cash_dividend, positive=False)
    return str((current + dividend - previous) / previous)
