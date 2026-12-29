"""Tests for international regions, regional channel tables, global presets, and Quick-Tune."""

from sdrad.bands import DemodMode, get_band, get_bands_for_region, parse_quick_tune
from sdrad.international import (
    REGIONS,
    WORLD_PRESETS,
    au_uhf_cb_channels,
    filter_world_presets,
    get_starter_presets_for_region,
    pmr446_channels,
    tokushou_channels,
    uk_cb_channels,
)


def test_all_world_regions_and_deemphasis():
    ids = {r.id for r in REGIONS}
    assert {"americas", "europe", "japan", "au_nz", "latam", "asia", "global"}.issubset(ids)
    assert len(WORLD_PRESETS) >= 130

    eu_bands = {b.id: b for b in get_bands_for_region("europe")}
    assert eu_bands["fm"].start_hz == 87_500_000
    assert eu_bands["fm"].step_hz == 100_000
    assert "sat" in eu_bands and "hf" in eu_bands

    jp_bands = {b.id: b for b in get_bands_for_region("japan")}
    assert jp_bands["fm"].start_hz == 76_000_000
    assert jp_bands["fm"].end_hz == 95_000_000

    for rid in ids:
        starters = get_starter_presets_for_region(rid)
        assert len(starters) == 8


def test_regional_channel_tables_exact_frequencies():
    pmr = pmr446_channels()
    assert len(pmr) == 16
    assert pmr[0][2] == 446_006_250
    assert pmr[7][2] == 446_093_750  # Ch 8 calling
    assert pmr[15][2] == 446_193_750

    ukcb = uk_cb_channels()
    assert len(ukcb) == 40
    assert ukcb[18][2] == 27_781_250  # UK CB Ch 19

    uhf = au_uhf_cb_channels()
    assert len(uhf) == 80
    assert uhf[4][2] == 476_525_000   # Ch 5 Emergency
    assert uhf[10][2] == 476_675_000  # Ch 11 Calling
    assert uhf[39][2] == 477_400_000  # Ch 40 Highway
    assert uhf[40][2] == 476_437_500  # Ch 41 narrowband offset

    toku = tokushou_channels()
    assert len(toku) == 20
    assert toku[0][2] == 422_050_000


def test_international_quick_tune_and_filters():
    t_pmr = parse_quick_tune("pmr 8")
    assert t_pmr is not None and t_pmr.freq_hz == 446_093_750 and t_pmr.mode == DemodMode.NFM

    t_uhf = parse_quick_tune("uhfcb 40")
    assert t_uhf is not None and t_uhf.freq_hz == 477_400_000 and t_uhf.mode == DemodMode.NFM

    t_uk = parse_quick_tune("ukcb 19")
    assert t_uk is not None and t_uk.freq_hz == 27_781_250 and t_uk.mode == DemodMode.NFM

    t_fn = parse_quick_tune("freenet 1")
    assert t_fn is not None and t_fn.freq_hz == 149_025_000

    t_wwv = parse_quick_tune("wwv 10")
    assert t_wwv is not None and t_wwv.freq_hz == 10_000_000 and t_wwv.mode == DemodMode.AM

    t_iss = parse_quick_tune("iss")
    assert t_iss is not None and t_iss.freq_hz == 145_800_000

    t_10m = parse_quick_tune("10m")
    assert t_10m is not None and t_10m.freq_hz == 28_400_000 and t_10m.mode == DemodMode.USB

    t_5g = parse_quick_tune("5.8 ghz")
    assert t_5g is not None and t_5g.freq_hz == 5_800_000_000

    # Filtering World Presets
    assert len(filter_world_presets("japan", "TOKYO")) >= 1
    assert len(filter_world_presets("sat", "ISS")) >= 2
    assert len(filter_world_presets("hf", "VOLMET")) >= 2
    assert len(get_band("walkie", region_id="europe").channels) == 22  # 16 PMR446 + 6 Freenet
