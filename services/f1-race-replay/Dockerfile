# F1 Race Replay (https://github.com/IAmTomShaw/f1-race-replay) in a browser.
#
# The upstream project is a desktop app (Arcade/OpenGL + PySide6), so this image
# runs it on a virtual display (Xvfb, software OpenGL via Mesa llvmpipe) and
# serves that display as a web page with noVNC. Home Assistant can then show it
# in a Webpage (iframe) card.
FROM ubuntu:24.04

# Upstream commit to build. Bump it to pick up new upstream changes.
ARG F1_REPLAY_REF=9b3e39f6a1497748fc33895e46f1240ac3b7684d

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-venv git ca-certificates tini \
        xvfb x11vnc openbox novnc websockify \
        libgl1 libgl1-mesa-dri libegl1 libglu1-mesa \
        libxkbcommon0 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-image0 \
        libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-shape0 libxcb-xinerama0 \
        libxcb-xkb1 libxcb-xfixes0 libxcb-sync1 libxcb-glx0 libxcb-util1 \
        libdbus-1-3 libfontconfig1 libfreetype6 libxrender1 libxi6 libxrandr2 \
        libxcursor1 libxinerama1 libxext6 libnss3 libasound2t64 fonts-dejavu-core fonts-noto-color-emoji \
    && rm -rf /var/lib/apt/lists/*

RUN git clone https://github.com/IAmTomShaw/f1-race-replay.git /app \
    && git -C /app checkout --quiet "${F1_REPLAY_REF}" \
    && rm -rf /app/.git

WORKDIR /app
RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt

COPY index.html /usr/share/novnc/index.html
COPY start.sh /usr/local/bin/start.sh
RUN chmod +x /usr/local/bin/start.sh

ENV PATH=/opt/venv/bin:$PATH \
    DISPLAY=:0 \
    RESOLUTION=1600x900 \
    LIBGL_ALWAYS_SOFTWARE=1 \
    QT_QPA_PLATFORM=xcb \
    PYTHONUNBUFFERED=1

# FastF1 downloads and the computed replay data; keep them on volumes so a race
# only has to be processed once.
VOLUME ["/app/.fastf1-cache", "/app/computed_data"]

EXPOSE 6080
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/usr/local/bin/start.sh"]
