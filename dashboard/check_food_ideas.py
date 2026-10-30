"""Check the native card with HA's installed PyYAML and Jinja2; no network needed."""

from datetime import datetime, timedelta
from pathlib import Path

import yaml
from jinja2 import StrictUndefined, meta
from jinja2.sandbox import SandboxedEnvironment


section = yaml.safe_load(Path(__file__).with_name("food-ideas.yaml").read_text(encoding="utf-8"))
assert section["type"] == "grid"
heading, picture, markdown = section["cards"]
assert heading["heading"] == "Food ideas" and heading["icon"] == "mdi:food"
assert picture["type"] == "picture" and picture["alt_text"]
assert picture["image"] == "/local/home-style/coffee-brunch.jpg"
assert picture["tap_action"] == picture["hold_action"] == {"action": "none"}
assert all(card["grid_options"]["columns"] == "full" for card in section["cards"])
assert markdown["type"] == "markdown"

environment = SandboxedEnvironment(undefined=StrictUndefined)
source = markdown["content"]
assert meta.find_undeclared_variables(environment.parse(source)) == {"now", "timedelta"}
assert all(word not in source.lower() for word in ("http", "token", "entity_id", "states("))
template = environment.from_string(source)


def render(at):
    return template.render(now=lambda: at, timedelta=timedelta).strip()


monday = datetime(2026, 10, 19, 9)
ideas = [render(monday + timedelta(days=day)) for day in range(7)]
titles = [idea.splitlines()[0] for idea in ideas]
assert len(set(titles)) == 7
for day, idea in enumerate(ideas):
    at_nine = monday + timedelta(days=day)
    assert render(at_nine - timedelta(minutes=1)) == ideas[(day - 1) % 7]
    assert render(at_nine + timedelta(days=7)) == idea
    assert "**Ingredients**" in idea and "**Make it**" in idea
    assert "Serves 1" in idea and "9:00 a.m." in idea
    assert "{{" not in idea and "{%" not in idea

print("Food ideas: YAML, seven unique recipes, native sandbox rendering and 9 a.m. rollover passed.")
