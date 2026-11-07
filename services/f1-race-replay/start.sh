#!/bin/sh
# Virtual display + window manager + VNC + noVNC, then keep the app running.
set -e

Xvfb "$DISPLAY" -screen 0 "${RESOLUTION}x24" -nolisten tcp &
for i in $(seq 1 50); do
    [ -e "/tmp/.X11-unix/X${DISPLAY#:}" ] && break
    sleep 0.1
done

openbox &

if [ -n "$VNC_PASSWORD" ]; then
    x11vnc -storepasswd "$VNC_PASSWORD" /tmp/vncpass >/dev/null
    VNC_AUTH="-rfbauth /tmp/vncpass"
else
    VNC_AUTH="-nopw"
fi
# VNC itself only listens inside the container; the browser reaches it via noVNC.
x11vnc -display "$DISPLAY" -forever -shared -localhost -rfbport 5900 $VNC_AUTH -quiet &

websockify --web /usr/share/novnc 6080 localhost:5900 &

# The race picker window. If it's closed, open it again.
while true; do
    python main.py || true
    sleep 2
done
