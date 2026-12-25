"""Offline tests for the technical analysis calculation. No network access."""

from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest

from db.models import SignalStrength, TechnicalIndicator
from engines.technical import (
    DATA_SOURCE,
    DISCLAIMER,
    _macd_signal,
    _overall_signal,
    _rsi_signal,
    compute_technical_analysis,
)


def _closes(bars: int, start: float = 550.0, seed: int = 7) -> pd.Series:
    """A reproducible random walk of daily closes on business days."""
    rng = np.random.default_rng(seed)
    index = pd.bdate_range("2026-01-05", periods=bars)
    return pd.Series(start + np.cumsum(rng.normal(0, 6, bars)), index=index)


def _indicator(result, prefix: str) -> TechnicalIndicator:
    return next(ind for ind in result.indicators if ind.name.startswith(prefix))


# ── Signal bands ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (85, SignalStrength.STRONG_SELL),
        (75, SignalStrength.SELL),
        (50, SignalStrength.NEUTRAL),
        (25, SignalStrength.BUY),
        (15, SignalStrength.STRONG_BUY),
    ],
)
def test_every_rsi_band_is_reachable(value: float, expected: SignalStrength) -> None:
    assert _rsi_signal(value) is expected


@pytest.mark.parametrize(
    ("gap", "price", "expected"),
    [
        (5.0, 550.0, SignalStrength.STRONG_BUY),  # 0.91% of price
        (2.0, 550.0, SignalStrength.BUY),  # 0.36%
        (0.5, 550.0, SignalStrength.NEUTRAL),  # 0.09%
        (-2.0, 550.0, SignalStrength.SELL),
        (-5.0, 550.0, SignalStrength.STRONG_SELL),
        (0.5, 20.0, SignalStrength.STRONG_BUY),  # the same gap is 2.5% of a US$20 stock
    ],
)
def test_macd_gap_is_judged_against_price(
    gap: float, price: float, expected: SignalStrength
) -> None:
    assert _macd_signal(gap, 0.0, price) is expected


def test_macd_with_no_price_is_neutral() -> None:
    assert _macd_signal(1.0, 0.0, 0.0) is SignalStrength.NEUTRAL


# ── Not enough bars ───────────────────────────────────────────────────────────


def test_six_months_reports_sma200_as_unavailable() -> None:
    """Six months is about 125 bars: SMA200 cannot exist and must not be invented."""
    result = compute_technical_analysis(_closes(125), "0700.HK", "6mo")
    ma = _indicator(result, "MA (")

    assert ma.available is False
    assert ma.signal is SignalStrength.NEUTRAL
    assert "SMA200 unavailable" in ma.description
    assert "needs 200 daily bars, 125 supplied" in ma.description
    assert "cross" not in ma.description
    assert ma.value == pytest.approx(_closes(125).tail(50).mean(), abs=0.01)
    assert any("MA (50/200) not counted" in note for note in result.notes)
    assert "Overall signal uses 3 of 4 indicators." in result.notes


def test_one_year_calculates_sma200() -> None:
    closes = _closes(260)
    result = compute_technical_analysis(closes, "0700.HK", "1y")
    ma = _indicator(result, "MA (")

    assert ma.available is True
    assert f"SMA200 {closes.tail(200).mean():.2f}" in ma.description
    assert result.notes == []


def test_too_few_bars_marks_everything_unavailable() -> None:
    result = compute_technical_analysis(_closes(10), "0700.HK", "1mo")

    assert len(result.indicators) == 4
    assert all(ind.available is False for ind in result.indicators)
    assert all(ind.value is None for ind in result.indicators)
    assert result.overall_signal is SignalStrength.NEUTRAL
    assert "Overall signal uses 0 of 4 indicators." in result.notes


def test_one_month_has_rsi_and_bands_but_no_macd() -> None:
    result = compute_technical_analysis(_closes(22), "0700.HK", "1mo")

    assert _indicator(result, "RSI").available is True
    assert _indicator(result, "Bollinger").available is True
    assert _indicator(result, "MACD").available is False
    assert _indicator(result, "MA (").available is False


def test_unavailable_indicators_do_not_dilute_the_overall_signal() -> None:
    strong_sell = TechnicalIndicator(
        name="RSI (14)", value=90.0, signal=SignalStrength.STRONG_SELL, description="x"
    )
    placeholder = TechnicalIndicator(
        name="MA (50/200)",
        value=None,
        signal=SignalStrength.NEUTRAL,
        description="x",
        available=False,
    )
    counted_neutral = placeholder.model_copy(update={"available": True})

    assert _overall_signal([strong_sell, placeholder]) is SignalStrength.STRONG_SELL
    assert _overall_signal([strong_sell, counted_neutral]) is SignalStrength.SELL
    assert _overall_signal([placeholder]) is SignalStrength.NEUTRAL


def test_flat_price_has_a_midpoint_rsi() -> None:
    index = pd.bdate_range("2026-01-05", periods=30)
    result = compute_technical_analysis(pd.Series(100.0, index=index), "TEST", "1mo")
    rsi = _indicator(result, "RSI")

    assert rsi.available is True
    assert rsi.value == 50.0
    assert rsi.signal is SignalStrength.NEUTRAL


def test_empty_series_raises() -> None:
    with pytest.raises(ValueError, match="No price data"):
        compute_technical_analysis(pd.Series(dtype=float), "0700.HK", "6mo")


# ── Values ────────────────────────────────────────────────────────────────────


def test_steady_rise_is_overbought() -> None:
    index = pd.bdate_range("2026-01-05", periods=60)
    closes = pd.Series(np.linspace(100.0, 160.0, 60), index=index)
    rsi = _indicator(compute_technical_analysis(closes, "TEST", "3mo"), "RSI")

    assert rsi.value == pytest.approx(100.0)
    assert rsi.signal is SignalStrength.STRONG_SELL


def test_bollinger_matches_a_direct_calculation() -> None:
    closes = _closes(125)
    window = closes.tail(20)
    upper = window.mean() + 2 * window.std(ddof=0)
    lower = window.mean() - 2 * window.std(ddof=0)
    bands = _indicator(compute_technical_analysis(closes, "0700.HK", "6mo"), "Bollinger")

    assert f"upper {upper:.2f}" in bands.description
    assert f"lower {lower:.2f}" in bands.description


def test_macd_matches_a_direct_calculation() -> None:
    closes = _closes(125)
    fast = closes.ewm(span=12, adjust=False).mean()
    slow = closes.ewm(span=26, adjust=False).mean()
    macd = _indicator(compute_technical_analysis(closes, "0700.HK", "6mo"), "MACD")

    assert macd.value == pytest.approx(float((fast - slow).iloc[-1]), abs=1e-4)


# ── Provenance ────────────────────────────────────────────────────────────────


def test_result_carries_provenance() -> None:
    closes = _closes(125)
    stamp = datetime(2026, 12, 25, 4, 0, tzinfo=timezone.utc)
    result = compute_technical_analysis(closes, "0700.hk", "6mo", currency="HKD", analyzed_at=stamp)

    assert result.ticker == "0700.HK"
    assert result.data_source == DATA_SOURCE
    assert "adjusted" in result.price_basis
    assert result.currency == "HKD"
    assert result.bars == 125
    assert result.first_bar == date(2026, 1, 5)
    assert result.last_bar == closes.index[-1].date()
    assert result.analyzed_at == stamp
    assert result.disclaimer == DISCLAIMER


def test_bars_from_another_source_can_be_labelled() -> None:
    result = compute_technical_analysis(
        _closes(125),
        "0700.HK",
        "6mo",
        data_source="Futu OpenAPI",
        price_basis="Daily close, forward-adjusted",
    )

    assert result.data_source == "Futu OpenAPI"
    assert result.price_basis == "Daily close, forward-adjusted"


def test_gaps_in_the_series_are_dropped() -> None:
    closes = _closes(125)
    closes.iloc[40] = np.nan
    result = compute_technical_analysis(closes, "0700.HK", "6mo")

    assert result.bars == 124
