"""Technical analysis engine: RSI, MACD, Bollinger Bands and moving averages.

Prices come from Yahoo Finance through yfinance. The calculation
(`compute_technical_analysis`) is kept apart from the download, so it can be
tested offline and run on bars from any other source.

The indicators are calculated here with pandas, so the formulas are in one
place and do not change with a library's defaults:

- RSI (14): Wilder's smoothing of gains and losses.
- MACD (12, 26, 9): difference of two exponential averages and its signal line.
- Bollinger Bands (20, 2): 20-bar mean, plus and minus two population
  standard deviations.
- SMA 50 and SMA 200: simple means.

Exponential averages are recursive and start from the first bar. Other vendors
seed them differently, use the sample standard deviation, or adjust prices
another way, so small differences from their figures are expected.

The output says where the prices came from, which bars were used and which
indicators could not be calculated. An indicator without enough bars is reported
as unavailable and left out of the overall signal. It is never estimated.
See ADR-011 in DECISIONS.md.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timezone

import pandas as pd
import yfinance as yf

from db.models import SignalStrength, TechnicalAnalysis, TechnicalIndicator
from observability.langfuse_setup import trace_tool

DATA_SOURCE = "Yahoo Finance (yfinance)"
PRICE_BASIS = "Daily close, adjusted for splits and dividends"
DISCLAIMER = "Calculated from public market data for demonstration. Not investment advice."

# Bars each indicator needs before its latest value exists.
RSI_BARS = 15  # 14 changes
MACD_BARS = 34  # 26-bar slow EMA, then a 9-bar signal line
BBANDS_BARS = 20
SMA_FAST_BARS = 50
SMA_SLOW_BARS = 200

# MACD histogram thresholds as a percentage of the latest close (ADR-011).
MACD_SIGNAL_PCT = 0.25
MACD_STRONG_PCT = 0.75

SIGNAL_WEIGHTS: dict[SignalStrength, int] = {
    SignalStrength.STRONG_BUY: 2,
    SignalStrength.BUY: 1,
    SignalStrength.NEUTRAL: 0,
    SignalStrength.SELL: -1,
    SignalStrength.STRONG_SELL: -2,
}


# ── Formulas ──────────────────────────────────────────────────────────────────


def rsi(close: pd.Series, length: int = 14) -> pd.Series:
    """Relative Strength Index with Wilder's smoothing."""
    change = close.diff()
    gain = change.clip(lower=0)
    loss = -change.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / length, adjust=False, min_periods=length).mean()
    avg_loss = loss.ewm(alpha=1 / length, adjust=False, min_periods=length).mean()
    result = 100 - 100 / (1 + avg_gain / avg_loss)
    # A price that has not moved has neither gains nor losses: call it the midpoint.
    return result.mask((avg_gain == 0) & (avg_loss == 0), 50.0)


def macd(
    close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[pd.Series, pd.Series]:
    """MACD line and its signal line."""
    fast_avg = close.ewm(span=fast, adjust=False, min_periods=fast).mean()
    slow_avg = close.ewm(span=slow, adjust=False, min_periods=slow).mean()
    line = fast_avg - slow_avg
    return line, line.ewm(span=signal, adjust=False, min_periods=signal).mean()


def bollinger(
    close: pd.Series, length: int = 20, width: float = 2.0
) -> tuple[pd.Series, pd.Series]:
    """Lower and upper Bollinger Bands, using the population standard deviation."""
    mean = close.rolling(length).mean()
    deviation = close.rolling(length).std(ddof=0)
    return mean - width * deviation, mean + width * deviation


def sma(close: pd.Series, length: int) -> pd.Series:
    """Simple moving average."""
    return close.rolling(length).mean()


# ── Signal bands ──────────────────────────────────────────────────────────────


def _rsi_signal(value: float) -> SignalStrength:
    """Classify RSI. The strong bands are checked first so they can be reached."""
    if value > 80:
        return SignalStrength.STRONG_SELL
    if value > 70:
        return SignalStrength.SELL
    if value < 20:
        return SignalStrength.STRONG_BUY
    if value < 30:
        return SignalStrength.BUY
    return SignalStrength.NEUTRAL


def _macd_signal(macd: float, signal: float, price: float) -> SignalStrength:
    """Classify the gap between the MACD and signal lines as a percentage of price.

    An absolute gap means different things at HK$550 and at US$20, so it is
    measured against the latest close.
    """
    if price <= 0:
        return SignalStrength.NEUTRAL
    pct = (macd - signal) / price * 100
    if pct > MACD_STRONG_PCT:
        return SignalStrength.STRONG_BUY
    if pct > MACD_SIGNAL_PCT:
        return SignalStrength.BUY
    if pct < -MACD_STRONG_PCT:
        return SignalStrength.STRONG_SELL
    if pct < -MACD_SIGNAL_PCT:
        return SignalStrength.SELL
    return SignalStrength.NEUTRAL


def _bb_signal(close: float, upper: float, lower: float) -> SignalStrength:
    if close > upper:
        return SignalStrength.SELL
    if close < lower:
        return SignalStrength.BUY
    return SignalStrength.NEUTRAL


def _ma_signal(close: float, ma50: float, ma200: float) -> SignalStrength:
    if ma50 > ma200 and close > ma50:
        return SignalStrength.BUY
    if ma50 < ma200 and close < ma50:
        return SignalStrength.SELL
    return SignalStrength.NEUTRAL


def _last(series: pd.Series | None) -> float | None:
    """Latest value of an indicator series, or None when it could not be calculated."""
    if series is None or series.empty:
        return None
    value = float(series.iloc[-1])
    return None if math.isnan(value) else value


def _unavailable(name: str, needs: int, bars: int) -> TechnicalIndicator:
    return TechnicalIndicator(
        name=name,
        value=None,
        signal=SignalStrength.NEUTRAL,
        description=f"Unavailable: needs {needs} daily bars, {bars} supplied",
        available=False,
    )


def _bar_date(label: object) -> date | None:
    """Calendar date of an index label, or None when the index is not dated."""
    if isinstance(label, datetime):
        return label.date()
    if isinstance(label, date):
        return label
    return None


def _overall_signal(indicators: list[TechnicalIndicator]) -> SignalStrength:
    """Average the signals of the indicators that could be calculated."""
    counted = [ind for ind in indicators if ind.available]
    if not counted:
        return SignalStrength.NEUTRAL
    avg = sum(SIGNAL_WEIGHTS[ind.signal] for ind in counted) / len(counted)
    if avg > 1:
        return SignalStrength.STRONG_BUY
    if avg > 0.3:
        return SignalStrength.BUY
    if avg < -1:
        return SignalStrength.STRONG_SELL
    if avg < -0.3:
        return SignalStrength.SELL
    return SignalStrength.NEUTRAL


def compute_technical_analysis(
    close: pd.Series,
    ticker: str,
    period: str,
    *,
    data_source: str = DATA_SOURCE,
    price_basis: str = PRICE_BASIS,
    currency: str | None = None,
    analyzed_at: datetime | None = None,
) -> TechnicalAnalysis:
    """Calculate the indicators from a series of daily closes.

    Args:
        close: Daily closing prices, oldest first, ideally indexed by date.
        ticker: Symbol the prices belong to.
        period: The window that was requested, e.g. "6mo".
        data_source: Where the prices came from.
        price_basis: Which price was used and how it was adjusted.
        currency: Currency of the prices, when known.
        analyzed_at: Time of the calculation. Defaults to now, in UTC.

    Returns:
        The analysis, with provenance and a note for every indicator that could
        not be calculated.

    Raises:
        ValueError: If there are no prices.
    """
    close = close.dropna()
    if close.empty:
        raise ValueError(f"No price data found for {ticker}")

    bars = len(close)
    current_price = float(close.iloc[-1])
    price_start = float(close.iloc[0])
    change_pct = ((current_price - price_start) / price_start) * 100

    indicators: list[TechnicalIndicator] = []

    # RSI (14)
    rsi_val = _last(rsi(close))
    if rsi_val is None:
        indicators.append(_unavailable("RSI (14)", RSI_BARS, bars))
    else:
        zone = "overbought" if rsi_val > 70 else "oversold" if rsi_val < 30 else "neutral zone"
        indicators.append(
            TechnicalIndicator(
                name="RSI (14)",
                value=round(rsi_val, 2),
                signal=_rsi_signal(rsi_val),
                description=f"RSI at {rsi_val:.1f} — {zone}",
            )
        )

    # MACD (12, 26, 9)
    macd_line, signal_line = macd(close)
    macd_val = _last(macd_line)
    signal_val = _last(signal_line)
    if macd_val is None or signal_val is None:
        indicators.append(_unavailable("MACD (12,26,9)", MACD_BARS, bars))
    else:
        side = "above" if macd_val > signal_val else "below"
        indicators.append(
            TechnicalIndicator(
                name="MACD (12,26,9)",
                value=round(macd_val, 4),
                signal=_macd_signal(macd_val, signal_val, current_price),
                description=(
                    f"MACD {macd_val:.4f}, signal {signal_val:.4f} — MACD {side} its signal line"
                ),
            )
        )

    # Bollinger Bands (20, 2)
    lower_band, upper_band = bollinger(close)
    lower = _last(lower_band)
    upper = _last(upper_band)
    if lower is None or upper is None:
        indicators.append(_unavailable("Bollinger Bands (20,2)", BBANDS_BARS, bars))
    else:
        indicators.append(
            TechnicalIndicator(
                name="Bollinger Bands (20,2)",
                value=round(current_price, 2),
                signal=_bb_signal(current_price, upper, lower),
                description=f"Price {current_price:.2f} | upper {upper:.2f} | lower {lower:.2f}",
            )
        )

    # Moving averages (50 and 200). Both are needed for a signal.
    ma50_val = _last(sma(close, SMA_FAST_BARS))
    ma200_val = _last(sma(close, SMA_SLOW_BARS))
    if ma50_val is None:
        indicators.append(_unavailable("MA (50/200)", SMA_FAST_BARS, bars))
    elif ma200_val is None:
        indicators.append(
            TechnicalIndicator(
                name="MA (50/200)",
                value=round(ma50_val, 2),
                signal=SignalStrength.NEUTRAL,
                description=(
                    f"SMA50 {ma50_val:.2f} | SMA200 unavailable: needs {SMA_SLOW_BARS} "
                    f"daily bars, {bars} supplied"
                ),
                available=False,
            )
        )
    else:
        relation = "above" if ma50_val > ma200_val else "below"
        indicators.append(
            TechnicalIndicator(
                name="MA (50/200)",
                value=round(ma50_val, 2),
                signal=_ma_signal(current_price, ma50_val, ma200_val),
                description=(
                    f"SMA50 {ma50_val:.2f} | SMA200 {ma200_val:.2f} — SMA50 {relation} SMA200"
                ),
            )
        )

    missing = [ind for ind in indicators if not ind.available]
    notes = [f"{ind.name} not counted: {ind.description}" for ind in missing]
    if missing:
        counted = len(indicators) - len(missing)
        notes.append(f"Overall signal uses {counted} of {len(indicators)} indicators.")

    return TechnicalAnalysis(
        ticker=ticker.upper(),
        period=period,
        price_current=round(current_price, 2),
        price_change_pct=round(change_pct, 2),
        indicators=indicators,
        overall_signal=_overall_signal(indicators),
        analyzed_at=analyzed_at or datetime.now(timezone.utc),
        data_source=data_source,
        price_basis=price_basis,
        currency=currency,
        bars=bars,
        first_bar=_bar_date(close.index[0]),
        last_bar=_bar_date(close.index[-1]),
        notes=notes,
        disclaimer=DISCLAIMER,
    )


def _currency(stock: yf.Ticker) -> str | None:
    """Currency Yahoo reports for the ticker.

    It is a label only, so a failed lookup is not fatal.
    """
    try:
        value = stock.fast_info["currency"]
    except Exception:  # yfinance raises several unrelated types here
        return None
    return str(value) if value else None


@trace_tool("get_technical_signals")
async def get_technical_signals(ticker: str, period: str = "6mo") -> TechnicalAnalysis:
    """Calculate RSI, MACD, Bollinger Bands and moving averages for a ticker.

    Args:
        ticker: Yahoo Finance symbol, e.g. "AAPL" or "0700.HK".
        period: Window of daily bars: 1mo, 3mo, 6mo, 1y or 2y. SMA200 needs 1y or 2y.

    Raises:
        ValueError: If Yahoo Finance returns no prices for the ticker.
    """
    stock = yf.Ticker(ticker.upper())
    df = stock.history(period=period, interval="1d", auto_adjust=True)

    if df.empty:
        raise ValueError(f"No price data found for {ticker}")

    return compute_technical_analysis(
        df["Close"],
        ticker,
        period,
        currency=_currency(stock),
    )
