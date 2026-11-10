"""Validate dashboard YAML sections and curated automations without network access."""

import json
from pathlib import Path

import yaml


ROOT = Path(__file__).parent

# 1. Verify home-style.json has clean navigation paths (no 'home-dashoard' typo).
style = json.loads((ROOT / "home-style.json").read_text(encoding="utf-8"))
for card in style["home_links"]["cards"][1:]:
    for sub in card["cards"]:
        nav = sub["tap_action"]["navigation_path"]
        assert "dashoard" not in nav, f"Typo still present in navigation_path: {nav}"
        assert nav in ("coffee", "gaming")

# 2. Verify home-barrie-weather.yaml compacts Barrie sensors and keeps conditional alerts.
weather_sec = yaml.safe_load((ROOT / "home-barrie-weather.yaml").read_text(encoding="utf-8"))
assert weather_sec["type"] == "grid"
alert_entities = [c["entity"] for c in weather_sec["cards"] if c.get("visibility")]
assert alert_entities == [
    "sensor.barrie_warnings",
    "sensor.barrie_watches",
    "sensor.barrie_advisories",
    "sensor.barrie_statements",
]
metric_tiles = [c["entity"] for c in weather_sec["cards"] if c.get("type") == "tile" and not c.get("visibility")]
assert len(metric_tiles) == 6

# 3. Verify automations.yaml matches the 6 smart presets.
automations = yaml.safe_load((ROOT / "automations.yaml").read_text(encoding="utf-8"))
assert len(automations) == 6
expected_ids = {
    "homeorch_alectra_off_peak",
    "homeorch_barrie_weather_alert",
    "homeorch_sunset_welcome_lights",
    "homeorch_away_all_off",
    "homeorch_low_battery_and_ink",
    "homeorch_workspace_comfort",
}
assert {a["id"] for a in automations} == expected_ids

# 4. Verify home-complete.yaml has all three views and no 29-tile Barrie clutter.
complete = yaml.safe_load((ROOT / "home-complete.yaml").read_text(encoding="utf-8"))
views = {v["path"]: v for v in complete["views"]}
assert set(views) == {"home", "coffee", "gaming"}
home_headings = [
    c["heading"]
    for sec in views["home"]["sections"]
    for c in sec.get("cards", [])
    if c.get("type") == "heading"
]
assert "Weather & Barrie" in home_headings
assert "Automations & Backups" in home_headings
assert "Barrie" not in home_headings

print("Dashboard & Automations validation passed.")
