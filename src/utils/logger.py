"""Library logging with no files, sinks or global configuration at import."""
import logging

class BoundLogger(logging.LoggerAdapter):
    def bind(self, **fields):
        return BoundLogger(self.logger, {**self.extra, **fields})


def get_logger(name: str):
    log = logging.getLogger(name)
    if not log.handlers:
        log.addHandler(logging.NullHandler())
    return BoundLogger(log, {})
