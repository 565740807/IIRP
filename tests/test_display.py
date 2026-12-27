"""Display settings (up/down colors) are saved once per instance and shared by every browser.

Uses a disposable iirp_v1_test_* database.
"""

from iirp.db import session
from iirp.models import Preferences

from tests.jobs.test_lifecycle import (  # noqa: F401
    clean_lifecycle,
    lifecycle_client,
    lifecycle_database,
)


def test_default_is_us_colors(lifecycle_client):  # noqa: F811
    state = lifecycle_client.get("/api/v1/display").json()
    assert state["colors"] == {"preset": "us", "up": None, "down": None}


def test_preset_and_custom_colors_round_trip_and_stay_out_of_preferences(lifecycle_client):  # noqa: F811
    saved = lifecycle_client.put("/api/v1/display", json={"colors": {"preset": "colorblind"}})
    assert saved.status_code == 200
    assert saved.json()["colors"]["preset"] == "colorblind"
    # Another browser reads the same value.
    assert lifecycle_client.get("/api/v1/display").json()["colors"]["preset"] == "colorblind"

    custom = lifecycle_client.put("/api/v1/display", json={"colors": {"preset": "custom", "up": "#1A7F37", "down": "#cf222e"}})
    assert custom.json()["colors"] == {"preset": "custom", "up": "#1a7f37", "down": "#cf222e"}
    # Choosing a preset keeps the custom colors for later.
    back = lifecycle_client.put("/api/v1/display", json={"colors": {"preset": "asia", "up": "#1a7f37", "down": "#cf222e"}})
    assert back.json()["colors"] == {"preset": "asia", "up": "#1a7f37", "down": "#cf222e"}
    assert back.json()["version"] > custom.json()["version"]

    with session() as s:
        row = s.get(Preferences, 1)
        assert row.values["display"]["colors"]["preset"] == "asia"
        assert "history_months" in row.values
    assert "display" not in lifecycle_client.get("/api/v1/preferences").json()["values"]


def test_invalid_colors_are_refused_with_message_codes(lifecycle_client):  # noqa: F811
    cases = [
        ({"preset": "custom", "up": "#00aa00"}, "display.custom_colors_required"),
        ({"preset": "custom", "up": "#00aa00", "down": "#00AA00"}, "display.colors_identical"),
        ({"preset": "custom", "up": "green", "down": "#aa0000"}, "display.color_invalid"),
    ]
    for colors, code in cases:
        refused = lifecycle_client.put("/api/v1/display", json={"colors": colors})
        assert refused.status_code == 409, colors
        assert refused.json()["detail"]["code"] == code
    assert lifecycle_client.put("/api/v1/display", json={"colors": {"preset": "pink"}}).status_code == 422
    assert lifecycle_client.get("/api/v1/display").json()["colors"]["preset"] == "us"


def test_theme_is_light_until_chosen_and_changes_nothing_else(lifecycle_client):  # noqa: F811
    assert lifecycle_client.get("/api/v1/display").json()["theme"] == "light"
    lifecycle_client.put("/api/v1/display", json={"colors": {"preset": "colorblind"}})
    for theme in ("dark", "system"):
        saved = lifecycle_client.put("/api/v1/display", json={"theme": theme}).json()
        assert (saved["theme"], saved["colors"]["preset"]) == (theme, "colorblind")
    # A change of another section keeps the theme.
    lifecycle_client.put("/api/v1/display", json={"colors": {"preset": "us"}})
    assert lifecycle_client.get("/api/v1/display").json()["theme"] == "system"
    assert lifecycle_client.put("/api/v1/display", json={"theme": "sepia"}).status_code == 422


def test_an_unknown_saved_theme_reads_as_light(lifecycle_client):  # noqa: F811
    lifecycle_client.put("/api/v1/display", json={"theme": "dark"})
    with session() as s, s.begin():
        row = s.get(Preferences, 1)
        row.values = {**row.values, "display": {**row.values["display"], "theme": "sepia"}}
    assert lifecycle_client.get("/api/v1/display").json()["theme"] == "light"


def test_font_is_the_devices_until_chosen_and_changes_nothing_else(lifecycle_client):  # noqa: F811
    assert lifecycle_client.get("/api/v1/display").json()["font"] == "device"
    lifecycle_client.put("/api/v1/display", json={"theme": "dark"})
    for font in ("plex", "hanken", "serif"):
        saved = lifecycle_client.put("/api/v1/display", json={"font": font}).json()
        assert (saved["font"], saved["theme"]) == (font, "dark")
    lifecycle_client.put("/api/v1/display", json={"theme": "light"})
    assert lifecycle_client.get("/api/v1/display").json()["font"] == "serif"
    assert lifecycle_client.put("/api/v1/display", json={"font": "comic"}).status_code == 422


def test_an_unknown_saved_font_reads_as_the_devices(lifecycle_client):  # noqa: F811
    lifecycle_client.put("/api/v1/display", json={"font": "plex"})
    with session() as s, s.begin():
        row = s.get(Preferences, 1)
        row.values = {**row.values, "display": {**row.values["display"], "font": "comic"}}
    assert lifecycle_client.get("/api/v1/display").json()["font"] == "device"
