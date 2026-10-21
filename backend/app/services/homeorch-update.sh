#!/bin/bash
# HomeOrch OS update helper.
#
# Installed by HomeOrch as /usr/local/sbin/homeorch-update (root:root 0755) together with a
# sudoers rule that lets the node's SSH user run exactly this file without a password. It only
# knows the fixed subcommands below, so the sudo rule never grants a general root shell.
#
#   homeorch-update version
#   homeorch-update refresh                    refresh package metadata
#   homeorch-update apply [held-package...]    install all updates except the held packages
#   homeorch-update reboot                     reboot in a few seconds
set -euo pipefail
export LC_ALL=C PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

VERSION=1
PKG_RE='^[A-Za-z0-9][A-Za-z0-9.+_:@-]{0,127}$'

if command -v apt-get >/dev/null 2>&1; then PM=apt
elif command -v dnf >/dev/null 2>&1; then PM=dnf
elif command -v pacman >/dev/null 2>&1; then PM=pacman
else PM=unknown
fi

die() { echo "homeorch-update: $*" >&2; exit 2; }

apt_unhold() {
  if [ "${#NEWLY_HELD[@]}" -gt 0 ]; then apt-mark unhold "${NEWLY_HELD[@]}" >/dev/null || true; fi
}

cmd="${1:-}"
[ $# -gt 0 ] && shift

case "$cmd" in
  version)
    echo "$VERSION"
    ;;
  refresh)
    case "$PM" in
      apt) apt-get update -q ;;
      dnf) dnf -q -y makecache ;;
      pacman) : ;;  # checkupdates syncs its own copy of the databases
      *) die "no supported package manager (apt, dnf or pacman)" ;;
    esac
    ;;
  apply)
    for p in "$@"; do [[ "$p" =~ $PKG_RE ]] || die "invalid package name: $p"; done
    case "$PM" in
      apt)
        export DEBIAN_FRONTEND=noninteractive
        # Hold the packages for this run only; packages the admin already held stay held.
        already_held="$(apt-mark showhold)"
        NEWLY_HELD=()
        for p in "$@"; do
          if dpkg-query -W "$p" >/dev/null 2>&1 && ! grep -qx -- "$p" <<<"$already_held"; then
            apt-mark hold "$p" >/dev/null
            NEWLY_HELD+=("$p")
          fi
        done
        trap apt_unhold EXIT
        apt-get update -q
        apt-get -y -q -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold full-upgrade
        apt-get -y -q autoremove
        ;;
      dnf)
        excludes=()
        for p in "$@"; do excludes+=("--exclude=$p"); done
        dnf -y upgrade --refresh ${excludes[@]+"${excludes[@]}"}
        ;;
      pacman)
        ignore=()
        if [ $# -gt 0 ]; then ignore=(--ignore "$(IFS=,; echo "$*")"); fi
        pacman -Syu --noconfirm ${ignore[@]+"${ignore[@]}"}
        ;;
      *) die "no supported package manager (apt, dnf or pacman)" ;;
    esac
    ;;
  reboot)
    # Delayed so the SSH command can return before the connection drops.
    if command -v systemd-run >/dev/null 2>&1; then
      systemd-run --quiet --on-active=3 /bin/systemctl reboot
    else
      nohup sh -c 'sleep 3; reboot' >/dev/null 2>&1 &
    fi
    echo "Reboot scheduled."
    ;;
  *)
    die "usage: homeorch-update version | refresh | apply [held-package...] | reboot"
    ;;
esac
