"""Side-effect-free legacy configuration defaults.

No environment or dotenv is loaded. This compatibility object is not used by
Dobar Quant. Legacy execution entrypoints are disabled independently.
"""
from dataclasses import dataclass, field
from typing import Optional

@dataclass(frozen=True)
class AlpacaConfig:
    api_key: Optional[str] = field(default=None, repr=False)
    secret_key: Optional[str] = field(default=None, repr=False)
    base_url: str = "https://paper-api.alpaca.markets"

@dataclass(frozen=True)
class NewsConfig:
    news_api_key: Optional[str] = field(default=None, repr=False)

@dataclass(frozen=True)
class RedditConfig:
    client_id: Optional[str] = field(default=None, repr=False)
    client_secret: Optional[str] = field(default=None, repr=False)
    user_agent: str = "DobarQuant-disabled-legacy"

@dataclass(frozen=True)
class TwitterConfig:
    api_key: Optional[str] = field(default=None, repr=False)
    api_secret: Optional[str] = field(default=None, repr=False)
    access_token: Optional[str] = field(default=None, repr=False)
    access_secret: Optional[str] = field(default=None, repr=False)

@dataclass(frozen=True)
class TradingConfig:
    max_position_size: float = 500.0
    max_portfolio_risk: float = 0.01
    trading_mode: str = "SIMULATED"
    database_url: str = "sqlite:///./legacy-research-only.db"

@dataclass(frozen=True)
class Config:
    alpaca: AlpacaConfig = field(default_factory=AlpacaConfig)
    news: NewsConfig = field(default_factory=NewsConfig)
    reddit: RedditConfig = field(default_factory=RedditConfig)
    twitter: TwitterConfig = field(default_factory=TwitterConfig)
    trading: TradingConfig = field(default_factory=TradingConfig)

config = Config()
