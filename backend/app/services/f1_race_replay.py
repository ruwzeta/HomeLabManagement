"""Catalog template for F1 Race Replay (github.com/IAmTomShaw/f1-race-replay).

The upstream project is a desktop app (Arcade/OpenGL + PySide6) with no web UI and no
published image. This template builds it on the node from the pinned upstream commit,
runs it on a virtual screen with software OpenGL (no GPU needed) and serves that screen
as a web page with noVNC on port 6080, so Home Assistant can show it in a Webpage card.
"""
from app.models import PortMapping, ServiceBuild, ServiceTemplate, VolumeMapping

# Bump this to build a newer upstream version; the image tag follows it.
F1_REPLAY_COMMIT = "9b3e39f6a1497748fc33895e46f1240ac3b7684d"

DOCKERFILE = r"""FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-venv ca-certificates tini \
        xvfb x11vnc openbox novnc websockify \
        libgl1 libgl1-mesa-dri libegl1 libglu1-mesa \
        libxkbcommon0 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-image0 \
        libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-shape0 libxcb-xinerama0 \
        libxcb-xkb1 libxcb-xfixes0 libxcb-sync1 libxcb-glx0 libxcb-util1 \
        libdbus-1-3 libfontconfig1 libfreetype6 libxrender1 libxi6 libxrandr2 \
        libxcursor1 libxinerama1 libxext6 libnss3 libasound2t64 \
        fonts-dejavu-core fonts-noto-color-emoji \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt
COPY . .
COPY <<'HTML' /usr/share/novnc/index.html
<!doctype html><meta charset="utf-8"><title>F1 Race Replay</title>
<script>
var p = new URLSearchParams(location.search);
["autoconnect", "reconnect"].forEach(function (k) { if (!p.has(k)) p.set(k, "true"); });
if (!p.has("resize")) p.set("resize", "scale");
location.replace("vnc.html?" + p.toString());
</script>
HTML
COPY --chmod=755 <<'SH' /usr/local/bin/start.sh
#!/bin/sh
Xvfb "$DISPLAY" -screen 0 "${RESOLUTION}x24" -nolisten tcp &
for i in $(seq 1 50); do [ -e "/tmp/.X11-unix/X${DISPLAY#:}" ] && break; sleep 0.1; done
openbox &
if [ -n "$VNC_PASSWORD" ]; then
    x11vnc -storepasswd "$VNC_PASSWORD" /tmp/vncpass >/dev/null
    VNC_AUTH="-rfbauth /tmp/vncpass"
else
    VNC_AUTH="-nopw"
fi
# VNC only listens inside the container; browsers reach it through noVNC.
x11vnc -display "$DISPLAY" -forever -shared -localhost -rfbport 5900 $VNC_AUTH -quiet &
websockify --web /usr/share/novnc 6080 localhost:5900 &
# The race picker; reopen it if it is closed.
while true; do python main.py || true; sleep 2; done
SH
ENV PATH=/opt/venv/bin:$PATH DISPLAY=:0 RESOLUTION=1600x900 \
    LIBGL_ALWAYS_SOFTWARE=1 QT_QPA_PLATFORM=xcb PYTHONUNBUFFERED=1
EXPOSE 6080
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/usr/local/bin/start.sh"]
"""

TEMPLATE = ServiceTemplate(
    id="f1-race-replay",
    name="F1 Race Replay",
    category="home",
    description=(
        "Replays Formula 1 races from real telemetry, served as a web page (noVNC) for a "
        "Home Assistant Webpage card. Built on the node on first deploy (about 700 MB, "
        "several minutes). Optional VNC_PASSWORD: then add ?password=... to the URL."
    ),
    image=f"homeorch/f1-race-replay:{F1_REPLAY_COMMIT[:12]}",
    build=ServiceBuild(
        context=f"https://github.com/IAmTomShaw/f1-race-replay.git#{F1_REPLAY_COMMIT}",
        dockerfile_inline=DOCKERFILE,
    ),
    default_ports=[PortMapping(host=6080, container=6080, protocol="tcp")],
    min_ram_mb=1024,
    min_cpu_cores=2.0,
    storage_requirements=[
        # FastF1 downloads and processed races, so each race is only processed once.
        VolumeMapping(host_path="./f1-race-replay/fastf1-cache", container_path="/app/.fastf1-cache", mode="rw"),
        VolumeMapping(host_path="./f1-race-replay/computed-data", container_path="/app/computed_data", mode="rw"),
    ],
    env_variables={"RESOLUTION": "1600x900", "VNC_PASSWORD": "", "TZ": "Etc/UTC"},
    shm_size="512m",
    docs_url="https://github.com/IAmTomShaw/f1-race-replay",
    default_enabled=False,
)
