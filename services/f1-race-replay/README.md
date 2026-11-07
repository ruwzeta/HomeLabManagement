# F1 Race Replay in Home Assistant

[F1 Race Replay](https://github.com/IAmTomShaw/f1-race-replay) is a desktop
Python app (Arcade/OpenGL for the replay, PySide6 for the race picker and the
insight windows). It has no web interface, so it can't be embedded directly.

This folder runs it in a container on a virtual screen (Xvfb, software OpenGL
through Mesa llvmpipe, so no GPU is needed) and serves that screen as a web
page with noVNC. Home Assistant shows the page in a Webpage card, and you use
the app inside the card with the mouse and keyboard as usual.

## Run it from HomeOrch

F1 Race Replay is in HomeOrch's service catalog (Home category). Enable it,
place it on a node and deploy. The node builds the image from the upstream
project on the first deploy, which takes several minutes. The template lives in
`backend/app/services/f1_race_replay.py`.

## Run it by hand

On any LAN machine with Docker (Docker Desktop on Windows works):

```sh
cd services/f1-race-replay
docker compose up -d --build
```

The first build downloads about 700 MB (PySide6 is most of it). Then open
`http://<that machine's LAN IP>:6080/`. The race picker opens: choose a year
and a race, and the replay opens on the same screen.

The first time a race is opened, FastF1 downloads and processes its telemetry,
which takes a few minutes. The results are kept in the `f1-fastf1-cache` and
`f1-computed-data` volumes, so the next time that race opens quickly.

If the race picker is closed, it opens again after two seconds.

## Add it to Home Assistant

Edit the dashboard, open the Sports view, add a **Webpage** card and give it
the URL above, or paste this in the card's code editor:

```yaml
type: iframe
url: http://<LAN IP>:6080/
aspect_ratio: 56%
grid_options:
  columns: full
```

The card only loads when Home Assistant itself is opened over plain `http`
(such as `http://10.0.0.178`). From an `https` address, such as remote access
through Nabu Casa, browsers block an `http` page inside it.

## Settings

Environment variables (put them in a `.env` file next to `docker-compose.yml`):

| Variable | Default | What it does |
| --- | --- | --- |
| `F1_REPLAY_PORT` | `6080` | Port on the host for the web page |
| `F1_REPLAY_RESOLUTION` | `1600x900` | Size of the virtual screen; the browser scales it to fit |
| `F1_REPLAY_VNC_PASSWORD` | empty | Password for the page. When set, add `?password=<it>` to the URL in Home Assistant |
| `TZ` | `Etc/UTC` | Time zone |

Without a password, anyone on the LAN who opens the port can use the app. It
has no access to anything outside its container.

## Updating

The upstream commit is pinned by `F1_REPLAY_REF` in the `Dockerfile`. Change it
to a newer commit and run `docker compose up -d --build`.
