# Home Assistant sports section

`sports.html` is a standalone NBA/MLB scoreboard for Home Assistant. It shows the selected day's games, local start times, live/final scores, and game status. It refreshes every minute while visible and reports unavailable data explicitly. No API key or custom integration is required; each viewing browser needs internet access to ESPN's public scoreboard API.

Copy `sports.html` to Home Assistant's `/config/www/sports.html`. If `www` did not exist when Home Assistant started, restart Core once. Open `/local/sports.html` to check it, then add the section in `home-sports.yaml` to the dashboard's Home view. Keep the iframe's default sandbox enabled. Increase the URL's `v` query value after updating the file to refresh browser caches.

Open `/local/sports.html?selftest=1` to run the nine embedded checks without fetching scores. Check NBA/MLB switching and date controls against live data after installation.

The installed Home dashboard was backed up on Home Assistant at `/config/sports-backups/home-before-sports-20261021.json`. To remove the widget, delete its section in the dashboard editor; restore that backup only with Core stopped if a full rollback is needed. The file contains public sports data only; keep credentials and other private files out of `www`, which Home Assistant serves without authentication.

## Home visuals, Coffee and Gaming

`home-style.json` defines the native picture cards, navigation buttons and view headers. Home has a small welcome image beside its quick actions and picture links to Coffee and Gaming. The complete Steam/PlayStation section moves from Home into Gaming, alongside the existing Dota 2 statistics. Empty editor placeholder sections are removed.

`food-ideas.yaml` adds a breakfast image and one of seven simple recipes to Coffee. It changes daily at 9 a.m. in Home Assistant's configured timezone, verified as `America/Toronto` on this installation. Recipes include ingredients, approximate preparation time and instructions; no extra integration or internet service is involved.

The three JPEGs live in `assets/` and are installed under `/config/www/home-style/`. They total about 335 KB and are served locally. `assets/README.md` records the exact prompts and built-in image generation mode.

`refresh-views.jq` updates the full dashboard storage envelope using the style JSON and a JSON conversion of the food YAML (read the YAML explicitly as UTF-8). It requires exactly one Home, Coffee and Gaming view and refuses duplicate installation. `check-refresh.jq` compares the result with the original, verifying retained cards, gaming relocation, Home badges and the storage envelope. `check_food_ideas.py` checks recipe rendering and the 9 a.m. boundary using Home Assistant's installed YAML/Jinja runtime.

The refresh was applied with Core stopped and an atomic file replacement. Its pre-change backup is `/config/dashboard-backups/home-before-style-20261022.json`. Any future direct storage edit or restoration must also happen with Core stopped. Routine card changes can use Home Assistant's dashboard editor.

## Pixel 10 Pro

`home-phone.yaml` is the native phone section installed after Quick actions in the Home view. It shows battery level, charging status, connection type, GPS zone, and the last reported geocoded address with its sensor update age. The map appears when the phone tracker has a known state. It uses the existing Mobile App entities; Network type was enabled in Home Assistant.

For GPS updates, enable Background location and Location zone under the Android app's Settings > Companion app > Manage sensors > Location sensors, allow background location access, and set Location sent to Exact. The app must be able to reach Home Assistant to send updates. See the [Companion location documentation](https://companion.home-assistant.io/docs/core/location/).

The section was saved through the dashboard editor without restarting Home Assistant. The original configuration is backed up locally in `.tmp/home-before-phone-20261022.yaml` (ignored by Git). To remove the change, delete the Pixel 10 Pro section in the dashboard editor. Keep configuration backups and screenshots out of Home Assistant's public `www` directory.

## F1 Race Replay

`home-f1-replay.yaml` is a Webpage card for the Sports view that shows [F1 Race Replay](https://github.com/IAmTomShaw/f1-race-replay). That project is a desktop app, so `services/f1-race-replay/` runs it in a container on a LAN machine and serves its screen as a web page (noVNC on port 6080). Start the container first, then add the card with that machine's LAN IP. The card works when Home Assistant is opened over `http`; browsers block it inside an `https` dashboard.

## Weather & Barrie Cleanup, Automations, and Backups

- `home-barrie-weather.yaml` replaces the 29 raw Environment Canada Barrie tiles and separate forecast card with conditional alert banners (`sensor.barrie_warnings`, `sensor.barrie_watches`, `sensor.barrie_advisories`, `sensor.barrie_statements`), the daily forecast, and 6 essential Barrie condition tiles (temperature, condition, precipitation chance, AQHI, UV index, wind speed).
- `automations.yaml` defines 6 curated smart automations tailored to the homelab's entities (`homeorch_alectra_off_peak`, `homeorch_barrie_weather_alert`, `homeorch_sunset_welcome_lights`, `homeorch_away_all_off`, `homeorch_low_battery_and_ink`, `homeorch_workspace_comfort`). They can also be installed directly from HomeOrch (**Home Assistant → Automations → Smart automations**).
- `home-automations.yaml` adds an **Automations & Backups** section to the Home view with toggle tiles for the 6 automations and a one-tap **Create Full HA Backup** button.
- `home-complete.yaml` is the full unified Lovelace configuration (`Home`, `Coffee`, and `Gaming` views) with relative view navigation (`coffee`, `gaming`). Run `python dashboard/check_dashboard.py` to validate all dashboard and automation files offline.
