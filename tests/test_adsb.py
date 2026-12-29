"""Tests for 1090 MHz Mode-S ADS-B decoder, Local CPR, metadata, squawk/emergency, exports, and SBS-1."""

import csv
import io
import json
from pathlib import Path
import socket
import time

from sdrad.engine.adsb import (
    ADSB_FREQ_HZ,
    ADSB_SAMPLE_RATE_HZ,
    AdsbDecoder,
    AdsbSbsServer,
    AdsbTracker,
    decode_cpr_local,
    decode_squawk_id13,
    encode_cpr_airborne,
    encode_df4_altitude,
    encode_df5_squawk,
    encode_df11_allcall,
    encode_df17_ident,
    encode_df17_position,
    encode_df17_velocity,
    encode_df20_altitude,
    encode_df21_squawk,
    encode_squawk_id13,
    haversine_nm,
    initial_bearing_deg,
    modes_crc24,
    synthesize_adsb_iq,
)
from sdrad.engine.adsb_meta import (
    decode_emitter_category,
    decode_us_n_number,
    is_military_icao,
    lookup_airline,
    lookup_country,
)
from sdrad.engine.controller import RadioController
from sdrad.presets import UserConfigStore


def test_adsb_modes_crc24_and_1bit_error_correction():
    frame = encode_df17_ident("A5F1C2", "UAL482", tc=4, category=3)
    assert len(frame) == 14
    assert modes_crc24(frame) == 0

    # Flip 1 bit inside payload and verify 1-bit FEC recovers the exact callsign
    corrupted = bytearray(frame)
    corrupted[5] ^= 0x04
    assert modes_crc24(bytes(corrupted)) != 0

    dec = AdsbDecoder()
    ac = dec.decode_frame(bytes(corrupted))
    assert ac is not None
    assert ac.icao == "A5F1C2"
    assert ac.callsign == "UAL482"
    assert ac.airline == "United Airlines"
    assert ac.category == "large"
    assert ac.country == "United States"
    assert ac.iso == "US"
    assert ac.registration.startswith("N")


def test_adsb_rf_iq_roundtrip_ident_cpr_position_and_velocity():
    lat_true, lon_true = 36.9123, -121.6543
    frames = [
        encode_df17_ident("A5F1C2", "UAL482", tc=4, category=5),
        encode_df17_position("A5F1C2", lat_true, lon_true, 34000, odd=False),
        encode_df17_position("A5F1C2", lat_true, lon_true, 34000, odd=True),
        encode_df17_velocity("A5F1C2", 462.0, 138.0, -1216),
    ]
    iq = synthesize_adsb_iq(frames, n_samples=65_536, amp=0.55, noise_std=0.015)

    dec = AdsbDecoder()
    n_ok = dec.process_iq(iq)
    assert n_ok == 4

    snap = dec.snapshot()
    assert snap["tracked_count"] == 1
    assert snap["with_position"] == 1
    ac = snap["aircraft"][0]
    assert ac["icao"] == "A5F1C2"
    assert ac["callsign"] == "UAL482"
    assert ac["airline"] == "United Airlines"
    assert ac["category"] == "heavy"
    assert ac["altitude_ft"] == 34000
    assert abs(ac["lat"] - lat_true) < 0.005
    assert abs(ac["lon"] - lon_true) < 0.005
    assert abs(ac["speed_kt"] - 462.0) < 3.0
    assert abs(ac["heading_deg"] - 138.0) < 2.0
    assert abs(ac["vrate_fpm"] - (-1216)) <= 64


def test_local_cpr_single_frame_decoding_and_hemispheres():
    test_cases = [
        # (ref_lat, ref_lon, true_lat, true_lon)
        (36.85, -121.75, 37.3215, -122.1042),   # NW hemisphere (~33 NM)
        (51.47, -0.45, 52.1100, 0.8500),        # Crossing prime meridian
        (-33.94, 151.18, -34.5200, 150.4500),   # SE hemisphere (Sydney)
        (-23.43, -46.47, -22.9100, -45.8000),   # SW hemisphere (Sao Paulo)
    ]
    for ref_lat, ref_lon, true_lat, true_lon in test_cases:
        for odd in (False, True):
            lat_cpr, lon_cpr = encode_cpr_airborne(true_lat, true_lon, odd=odd)
            pos = decode_cpr_local(lat_cpr, lon_cpr, odd=odd, ref_lat=ref_lat, ref_lon=ref_lon)
            assert pos is not None
            assert abs(pos[0] - true_lat) < 0.005
            assert abs(pos[1] - true_lon) < 0.005


def test_tracker_home_qth_single_frame_position_distance_bearing_and_polar():
    tracker = AdsbTracker()
    home_lat, home_lon = 36.85, -121.75
    tracker.set_home_location(home_lat, home_lon)

    # Send ONLY ONE position frame (even only) — Local CPR must decode immediately
    north_lat, north_lon = 37.85, -121.75  # ~60 NM due North (bearing ~0 deg -> sector 0)
    east_lat, east_lon = 36.85, -120.50    # due East (bearing ~90 deg -> sector 9)
    tracker.decode_frame(encode_df17_position("A5F1C2", north_lat, north_lon, 30000, odd=False))
    tracker.decode_frame(encode_df17_position("A19B44", east_lat, east_lon, 25000, odd=True))

    snap = tracker.snapshot()
    assert snap["home_lat"] == home_lat
    assert snap["home_lon"] == home_lon
    assert snap["with_position"] == 2
    assert len(snap["polar_max_nm"]) == 36

    by_icao = {a["icao"]: a for a in snap["aircraft"]}
    ac_n = by_icao["A5F1C2"]
    assert abs(ac_n["lat"] - north_lat) < 0.005
    assert abs(ac_n["lon"] - north_lon) < 0.005
    assert 58.0 <= ac_n["distance_nm"] <= 62.0
    assert ac_n["bearing_deg"] < 2.0 or ac_n["bearing_deg"] > 358.0

    ac_e = by_icao["A19B44"]
    expected_e_dist = haversine_nm(home_lat, home_lon, east_lat, east_lon)
    expected_e_brg = initial_bearing_deg(home_lat, home_lon, east_lat, east_lon)
    assert abs(ac_e["distance_nm"] - expected_e_dist) < 0.5
    assert abs(ac_e["bearing_deg"] - expected_e_brg) < 1.0

    # Polar sector buckets should record the max NM in sector 0/35 (North) and sector 8/9 (East)
    north_sector = int(ac_n["bearing_deg"] // 10.0) % 36
    assert north_sector in (0, 35)
    assert snap["polar_max_nm"][north_sector] >= 58.0
    east_sector = int(ac_e["bearing_deg"] // 10.0) % 36
    assert snap["polar_max_nm"][east_sector] >= expected_e_dist - 0.5

    # Clearing home location clears distance/bearing and resets polar buckets
    tracker.set_home_location(None, None)
    snap2 = tracker.snapshot()
    assert snap2["home_lat"] is None
    assert snap2["home_lon"] is None
    assert all(v == 0.0 for v in snap2["polar_max_nm"])
    assert all(a["distance_nm"] is None and a["bearing_deg"] is None for a in snap2["aircraft"])


def test_offline_aircraft_metadata_us_n_number_country_airline_category():
    # Deterministic US N-number endpoints & samples
    assert decode_us_n_number("A00001") == "N1"
    assert decode_us_n_number("A00002") == "N1A"
    assert decode_us_n_number("A00003") == "N1AA"
    assert decode_us_n_number("A00259") == "N1ZZ"
    assert decode_us_n_number("A0025A") == "N10"
    assert decode_us_n_number("ADF7C7") == "N99999"
    assert decode_us_n_number("A00000") == ""
    assert decode_us_n_number("ADF7C8") == ""
    assert decode_us_n_number("400A1B") == ""  # UK, not US

    # Country & military lookup
    assert lookup_country("A5F1C2") == ("United States", "US", "🇺🇸")
    assert lookup_country("AE1234") == ("United States (Military)", "US", "🇺🇸")
    assert is_military_icao("AE1234") is True
    assert is_military_icao("A5F1C2") is False
    assert lookup_country("C01234")[1] == "CA"
    assert lookup_country("400A1B")[1] == "GB"
    assert lookup_country("3C4567")[1] == "DE"
    assert lookup_country("380123")[1] == "FR"
    assert lookup_country("841234")[1] == "JP"
    assert lookup_country("7C1234")[1] == "AU"
    assert lookup_country("E41234")[1] == "BR"
    assert lookup_country("0D0123")[1] == "MX"
    assert lookup_country("780123")[1] == "CN"
    assert lookup_country("800123")[1] == "IN"

    # Airline lookup
    assert lookup_airline("UAL482") == "United Airlines"
    assert lookup_airline("AAL100") == "American Airlines"
    assert lookup_airline("DAL88") == "Delta Air Lines"
    assert lookup_airline("SWA1904") == "Southwest Airlines"
    assert lookup_airline("FDX310") == "FedEx Express"
    assert lookup_airline("BAW117") == "British Airways"
    assert lookup_airline("DLH400") == "Lufthansa"
    assert lookup_airline("UAE215") == "Emirates"
    assert lookup_airline("N172SP") == ""

    # Emitter category decoding
    assert decode_emitter_category(4, 1) == "light"
    assert decode_emitter_category(4, 3) == "large"
    assert decode_emitter_category(4, 5) == "heavy"
    assert decode_emitter_category(4, 6) == "military"
    assert decode_emitter_category(4, 7) == "rotorcraft"
    assert decode_emitter_category(3, 6) == "uav"
    assert decode_emitter_category(4, 0) == "unknown"
    assert decode_emitter_category(4, 3, is_military=True) == "military"


def test_modes_squawk_emergency_and_short_long_frames():
    # Squawk ID13 roundtrip
    for sq in ("1200", "7700", "7600", "7500", "0000", "7777", "4215"):
        assert decode_squawk_id13(encode_squawk_id13(sq)) == sq

    tracker = AdsbTracker()
    # DF11 all-call establishes ICAO, DF4 updates altitude, DF5 sets squawk 7700 (EMERGENCY)
    ac_11 = tracker.decode_frame(encode_df11_allcall("A5F1C2"))
    assert ac_11 is not None and ac_11.icao == "A5F1C2"

    ac_4 = tracker.decode_frame(encode_df4_altitude("A5F1C2", 18500))
    assert ac_4 is not None and ac_4.altitude_ft == 18500

    ac_5 = tracker.decode_frame(encode_df5_squawk("A5F1C2", "7700"))
    assert ac_5 is not None
    assert ac_5.squawk == "7700"
    assert ac_5.emergency == "EMERGENCY"

    # DF20 altitude & DF21 squawk 7600 (RADIO_FAIL) and 7500 (HIJACK)
    tracker.decode_frame(encode_df20_altitude("A19B44", 24000))
    tracker.decode_frame(encode_df21_squawk("A19B44", "7600"))
    tracker.decode_frame(encode_df21_squawk("A84E10", "7500"))

    snap = tracker.snapshot()
    assert snap["emergency_count"] == 3
    by_icao = {a["icao"]: a for a in snap["aircraft"]}
    assert by_icao["A5F1C2"]["emergency"] == "EMERGENCY"
    assert by_icao["A19B44"]["altitude_ft"] == 24000
    assert by_icao["A19B44"]["emergency"] == "RADIO_FAIL"
    assert by_icao["A84E10"]["emergency"] == "HIJACK"

    # Over-the-air IQ roundtrip with DF17 + 56-bit DF5 squawk 7700
    iq_tracker = AdsbTracker()
    frames = [
        encode_df17_ident("A5F1C2", "UAL482", tc=4, category=3),
        encode_df5_squawk("A5F1C2", "7700"),
    ]
    iq = synthesize_adsb_iq(frames, n_samples=65_536, amp=0.55, noise_std=0.015)
    assert iq_tracker.process_iq(iq) == 2
    ac_iq = iq_tracker.snapshot()["aircraft"][0]
    assert ac_iq["squawk"] == "7700"
    assert ac_iq["emergency"] == "EMERGENCY"


def test_export_csv_and_geojson():
    tracker = AdsbTracker()
    tracker.set_home_location(36.85, -121.75)
    tracker.decode_frame(encode_df17_ident("A5F1C2", "UAL482", tc=4, category=5))
    tracker.decode_frame(encode_df17_position("A5F1C2", 37.10, -121.90, 34000, odd=False))
    tracker.decode_frame(encode_df17_position("A5F1C2", 37.12, -121.92, 34100, odd=True))
    tracker.decode_frame(encode_df17_velocity("A5F1C2", 460.0, 135.0, 0))
    tracker.decode_frame(encode_df5_squawk("A5F1C2", "7700"))

    # CSV export
    csv_text = tracker.export_csv()
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 1
    row = rows[0]
    assert row["icao"] == "A5F1C2"
    assert row["callsign"] == "UAL482"
    assert row["airline"] == "United Airlines"
    assert row["category"] == "heavy"
    assert row["squawk"] == "7700"
    assert row["emergency"] == "EMERGENCY"
    assert row["iso"] == "US"
    assert float(row["distance_nm"]) > 10.0

    # GeoJSON export
    gj = json.loads(tracker.export_geojson())
    assert gj["type"] == "FeatureCollection"
    assert gj["metadata"]["tracked_count"] == 1
    point_feats = [f for f in gj["features"] if f["geometry"]["type"] == "Point"]
    trail_feats = [f for f in gj["features"] if f["geometry"]["type"] == "LineString"]
    assert len(point_feats) == 1
    assert len(trail_feats) == 1
    pt = point_feats[0]
    assert pt["properties"]["icao"] == "A5F1C2"
    assert pt["properties"]["emergency"] == "EMERGENCY"
    assert abs(pt["geometry"]["coordinates"][0] - (-121.92)) < 0.01
    assert abs(pt["geometry"]["coordinates"][1] - 37.12) < 0.01


def test_sbs1_tcp_server_broadcast():
    srv = AdsbSbsServer(host="127.0.0.1", port=0)
    tracker = AdsbTracker()
    tracker.set_home_location(36.85, -121.75)
    tracker.set_sbs_server(srv)

    port = srv.start()
    assert srv.is_running
    assert port > 0
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2.0) as client:
            client.settimeout(2.0)
            # Wait briefly for accept thread to register client
            deadline = time.monotonic() + 1.0
            while srv.client_count < 1 and time.monotonic() < deadline:
                time.sleep(0.02)
            assert srv.client_count == 1

            tracker.decode_frame(encode_df17_ident("A5F1C2", "UAL482", tc=4, category=3))
            tracker.decode_frame(encode_df17_position("A5F1C2", 37.05, -121.85, 32000, odd=False))
            tracker.decode_frame(encode_df17_velocity("A5F1C2", 450.0, 140.0, 0))

            data = b""
            deadline = time.monotonic() + 1.0
            while b"MSG,4," not in data and time.monotonic() < deadline:
                try:
                    chunk = client.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                except socket.timeout:
                    break
            text = data.decode("ascii")
            assert "MSG,1,1,1,A5F1C2," in text and "UAL482" in text
            assert "MSG,3,1,1,A5F1C2," in text and "32000" in text
            assert "MSG,4,1,1,A5F1C2," in text
    finally:
        srv.stop()
        assert not srv.is_running


def test_controller_switches_between_radio_and_adsb_1090_demo(tmp_path: Path):
    store = UserConfigStore(path=tmp_path / "settings.json")
    ctrl = RadioController(config_store=store, force_demo=True, host_audio_enabled=False)
    ctrl.start(use_demo=True)
    try:
        ctrl.tune(88_100_000)
        assert ctrl.app_mode == "radio"

        # Set home location so demo flights also populate distance, bearing, and polar_max_nm
        ctrl.adsb.set_home_location(36.85, -121.75)

        # Switch to 1090 MHz ADS-B radar mode
        ctrl.set_app_mode("adsb")
        assert ctrl.app_mode == "adsb"
        assert ctrl.source is not None
        assert ctrl.source.sample_rate_hz == ADSB_SAMPLE_RATE_HZ
        assert ctrl.source.center_freq_hz == ADSB_FREQ_HZ

        # Wait briefly for demo RF traffic to decode live flights with positions, metadata, and squawk
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            snap = ctrl.adsb.snapshot()
            if snap["with_position"] >= 3 and any(a["squawk"] for a in snap["aircraft"]):
                break
            time.sleep(0.05)

        adsb_snap = ctrl.adsb.snapshot()
        assert adsb_snap["tracked_count"] >= 3
        assert adsb_snap["with_position"] >= 3
        assert any(a["squawk"] for a in adsb_snap["aircraft"])
        assert any(a["airline"] for a in adsb_snap["aircraft"])
        assert any(a["registration"] for a in adsb_snap["aircraft"])
        assert any(a["category"] in ("large", "heavy", "light") for a in adsb_snap["aircraft"])
        assert any(a["distance_nm"] is not None and a["bearing_deg"] is not None for a in adsb_snap["aircraft"])
        assert any(v > 0.0 for v in adsb_snap["polar_max_nm"])

        # Switch back to Radio mode and confirm 88.1 MHz & 1.44 MSps default are restored
        ctrl.set_app_mode("radio")
        assert ctrl.app_mode == "radio"
        assert ctrl.freq_hz == 88_100_000
        assert ctrl.source.sample_rate_hz == 1_440_000
    finally:
        ctrl.stop()
