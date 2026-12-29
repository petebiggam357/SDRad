"""Tests for built-in radio bands, named channels, and Quick-Tune parser."""

from sdrad.bands import BANDS_BY_ID, DemodMode, format_freq_mhz, parse_quick_tune


def test_quick_tune_numeric_frequencies():
    t1 = parse_quick_tune("99.5")
    assert t1 is not None
    assert t1.freq_hz == 99_500_000
    assert t1.mode == DemodMode.WFM
    assert t1.band_id == "fm"

    t2 = parse_quick_tune("162.55")
    assert t2 is not None
    assert t2.freq_hz == 162_550_000
    assert t2.mode == DemodMode.NFM
    assert t2.band_id == "wx"

    t3 = parse_quick_tune("146.520 mhz")
    assert t3 is not None
    assert t3.freq_hz == 146_520_000
    assert t3.mode == DemodMode.NFM
    assert t3.band_id == "ham2m"

    t4 = parse_quick_tune("118.7")
    assert t4 is not None
    assert t4.freq_hz == 118_700_000
    assert t4.mode == DemodMode.AM

    t5 = parse_quick_tune("7200 khz")
    assert t5 is not None
    assert t5.freq_hz == 7_200_000


def test_quick_tune_named_channels():
    wx = parse_quick_tune("wx 1")
    assert wx is not None
    assert wx.freq_hz == 162_550_000
    assert wx.band_id == "wx"

    marine_ctx = parse_quick_tune("ch 16", active_band_id="marine")
    assert marine_ctx is not None
    assert marine_ctx.freq_hz == 156_800_000
    assert marine_ctx.band_id == "marine"

    walkie_ctx = parse_quick_tune("ch 16", active_band_id="walkie")
    assert walkie_ctx is not None
    assert walkie_ctx.freq_hz == 462_575_000
    assert walkie_ctx.band_id == "walkie"

    frs = parse_quick_tune("frs 5")
    assert frs is not None
    assert frs.freq_hz == 462_662_500

    murs = parse_quick_tune("murs 3")
    assert murs is not None
    assert murs.freq_hz == 151_940_000

    cb = parse_quick_tune("cb 19")
    assert cb is not None
    assert cb.freq_hz == 27_185_000
    assert cb.mode == DemodMode.AM

    rail = parse_quick_tune("aar 42")
    assert rail is not None
    assert rail.freq_hz == 160_110_000 + 42 * 15_000


def test_band_tables_completeness():
    assert len(BANDS_BY_ID["wx"].channels) == 7
    assert len(BANDS_BY_ID["cb"].channels) == 40
    assert len(BANDS_BY_ID["walkie"].channels) == 27  # 22 FRS/GMRS + 5 MURS
    assert len(BANDS_BY_ID["rail"].channels) == 91    # AAR 07..97
    assert format_freq_mhz(156_800_000) == "156.800"
    assert format_freq_mhz(462_562_500) == "462.5625"
