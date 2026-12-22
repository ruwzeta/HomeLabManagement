# Running HomeOrch on Windows (Docker Desktop)

## Start

Double-click **`Start-HomeOrch.cmd`**, or from PowerShell in this folder:

```powershell
.\start-homeorch.ps1            # start (builds the image the first time)
.\start-homeorch.ps1 -Rebuild   # rebuild after changing code
.\start-homeorch.ps1 -Logs      # follow logs
.\start-homeorch.ps1 -Stop      # stop (data is kept)
```

On first run the script:

- starts Docker Desktop if it isn't running
- writes `.env` with a random API token and this PC's LAN IP
- builds and starts the `homeorch` container on port 8000
- copies the token to your clipboard and opens http://localhost:8000

Paste the token when the dashboard asks for it. It's saved in `.env` if you need it again.

## What you'll see

The dashboard starts with one node, **This host**: Docker Desktop on this PC. Click **Test SSH**, then
**Discover hardware** on its card. The **Containers** tab lists everything running in Docker Desktop.

HomeOrch doesn't scan your LAN. To add your other machines, open **Nodes → Add node** and enter each one's IP,
SSH user and key. Each machine needs Docker and an SSH server (see "Preparing your nodes" in README.md).
SSH keys come from `C:\Users\<you>\.ssh`, mounted read-only into the container. In the node form, give the
key path as `/root/.ssh/id_ed25519` (or `id_rsa`).

## Dev Servers tab

The **Dev Servers** tab lists everything on this PC that's listening on a port and looks like a dev server (Vite,
Next.js, Uvicorn, Django, Flask, Streamlit, Jupyter, plain Node/Python, ports forwarded from WSL...). Each entry shows
its port, project folder, command, uptime, CPU and memory.

- **Open**: click the port.
- **Stop**: ends the whole process tree, e.g. `npm run dev` and the Vite process under it. Your terminal stays open.
- **Restart**: stops the server and starts the same command again in the same folder. After a restart it runs in the
  background under HomeOrch, so its output shows under **Logs** in the dashboard instead of in your terminal.
- **Save** (bookmark icon) or **Add server**: saves a folder + command so you can start and stop it here later.

To see this, HomeOrch needs a small helper running directly on Windows, because the dashboard itself lives in a
container. `start-homeorch.ps1` sets it up the first time (in `host-agent\.venv`, with `psutil`) and starts it hidden
in the background. It listens only on `127.0.0.1:8765` and needs the same API token as the dashboard.
`.\start-homeorch.ps1 -Stop` stops it. Dev servers you started keep running.

Toggle **All listening ports** to also see other apps, Docker Desktop and system services. HomeOrch won't let you
stop Docker, WSL, system processes or your terminal.

## GPU tab and Gaming mode

HomeOrch's container can't see this PC's graphics card, so the host agent runs Windows' own `nvidia-smi` for it. After
updating from a version without the **GPU** tab, run `.\start-homeorch.ps1 -Rebuild` once: it restarts the agent too.
The card then shows up in the GPU tab, and in Analytics and the Smart Planner, without setting anything.

Press **Gaming mode** before you play. HomeOrch then:

1. stops GPU jobs (ML Studio runs, AI Lab jobs). You're asked first if any are running, because training can't
   continue from where it stopped yet;
2. stops every Docker container that was given the GPU, Ollama and vLLM included, so nothing loads a model mid-game;
3. unloads models from Ollama or llama.cpp servers that run outside Docker, if you registered them in AI Lab;
4. shows how much GPU memory is free, or what is still using it.

New GPU jobs are refused until you press **End gaming**, which also starts the stopped containers again.

## Files tab (this PC's drives)

"This host" is the inside of the HomeOrch container, not your C: drive. To browse and copy files on this PC (and other Windows PCs) from the **Files** tab, turn on Windows' OpenSSH Server once, in an **admin** PowerShell:

```powershell
Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
Start-Service sshd; Set-Service sshd -StartupType Automatic
```

Then **Nodes → Add node**: hostname `host.docker.internal` for this PC (its LAN IP for other PCs), OS **Windows (OpenSSH, files only)**, port 22, your Windows user name, and either your password or a key. Admin accounts see every drive. The installer adds a firewall rule for port 22 on private networks; don't forward it on your router.

## Opening it from other devices (phone, laptop)

Run this once in an **admin** PowerShell to allow port 8000 on private networks:

```powershell
New-NetFirewallRule -DisplayName "HomeOrch 8000" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private
```

Then browse to `http://<this-PC-IP>:8000`. Don't forward port 8000 on your router. For remote access, use
Tailscale or WireGuard.

## Notes

- Data for this setup is stored in `homeorch-data\`. The old demo database in `backend\data\` (fake 192.168.1.10x
  nodes) isn't used.
- Stacks you deploy to "This host" go in `/opt/homelab` inside Docker Desktop's Linux VM, not on your C: drive.
- If your LAN IP changes, edit `HOMEORCH_LOCAL_HOSTNAME` in `.env` and run `.\start-homeorch.ps1` again.
  To see your IP: `ipconfig`.
