# gametune

See and change the Linux settings that matter for gaming, from one window.
Made for random stutter: the frame time (ms) jumps while the ping stays low.

- Shows each setting with a colour dot: green = good, orange = could be better, red = hurts games, grey = not on this PC.
- **X3D cache mode** (AMD Ryzen X3D CPUs): `cache` puts games on the cores with the big cache. Change it, and tick **Keep after reboot** to keep it.
- **CPU governor** and **power profile** (power-profiles-daemon): see and change them.
- **NVIDIA GPU**: load, VRAM, temperature and power state (read only).
- **RAM** and swap use, and **GameMode** (installed or not).
- **Monitors**: refresh rate of each screen, a warning when they differ (e.g. 180 Hz + 60 Hz), and an on/off switch for the second screen (KDE Plasma).
- **Allow tearing (KDE)**: see and switch KWin's tearing for fullscreen games.
- **CS2**: display mode and V-Sync, and a **core lock** for the running game (keeps it on the big-cache cores until it closes).
- **Launch options as switches**: core lock, gamescope, native Wayland and the stutter recorder are each on/off. Anything else you typed in Steam (like `-novid`) is kept.
- **NVIDIA shader cache**: size used, the biggest game's share, the active limit (also inside the running game), a 12 GB limit for all apps, and a clear button.
- **Stutter recorder**: logs every frame with MangoHud and shows a report: average and 1% low FPS, every spike with CPU/GPU load, clocks and swap at that moment, and a likely cause. `gametune --report` prints it in a terminal.
- **Lag watch (network)**: while you play, pings three steps once a second: your router (home), a public DNS server (your internet line) and the nearest Valve relay (the route CS2 uses). The report says where lag comes from: home (cable, Wi-Fi, router), your internet line (ISP, downloads), the route to Valve, or not the network. Also shows the link type (Ethernet, Wi-Fi, VPN) and network card errors. Valve relays ignore some pings on purpose, so their loss is not counted. The relay list is downloaded from Steam's public API and cached for 7 days. `gametune --lag` runs it in a terminal (`--lag report`, `--lag stop`).
- **Background apps** that eat RAM while you play (browsers, OBS, Discord…).
- Optional live refresh (off by default, so it doesn't poll the GPU while you play). `gametune --check` prints the same thing in a terminal.

Version 0.1.0. Python + PySide6.

## Install

Requirements: Linux, Python 3.10+, PySide6, polkit (`pkexec`). Optional: MangoHud (stutter recorder), gamescope.

```fish
sudo pacman -S --needed pyside6 polkit mangohud gamescope                # Arch / CachyOS
sudo apt install python3-pyside6.qtwidgets policykit-1 mangohud gamescope # Debian / Ubuntu
sudo dnf install python3-pyside6 polkit mangohud gamescope                # Fedora
```

Get the code and run it:

```fish
git clone https://github.com/Muzasio/game-toolkit
cd game-toolkit/gametune
PYTHONPATH=src python3 -m gametune
```

Without the next step the window is **read only**.

### Allow changes (root helper)

Changes go through a small helper that only accepts a fixed list of settings and values.
Copy it to a root-owned place so nobody can edit it:

```fish
sudo install -o root -g root -m 755 src/gametune/helper.py /usr/local/libexec/gametune-helper
```

gametune asks for your password (pkexec) each time you apply a change.
Power profile changes need no password.

### Menu entry (optional)

```fish
mkdir -p ~/.local/share/applications
printf '[Desktop Entry]\nType=Application\nName=gametune\nComment=Gaming settings\nExec=env PYTHONPATH=%s/src python3 -m gametune\nIcon=applications-games\nCategories=Game;\n' (pwd) > ~/.local/share/applications/gametune.desktop
```

### Remove

```fish
sudo rm -f /usr/local/libexec/gametune-helper /etc/udev/rules.d/90-gametune-x3d.rules
rm -f ~/.local/share/applications/gametune.desktop
```

Then delete the `gametune` folder.

## Files it changes

| File | When |
|---|---|
| `/sys/bus/platform/drivers/amd_x3d_vcache/*/amd_x3d_mode` | Apply on X3D mode (until reboot) |
| `/sys/devices/system/cpu/cpu*/cpufreq/scaling_governor` | Apply on CPU governor (until reboot) |
| `/etc/udev/rules.d/90-gametune-x3d.rules` | Keep after reboot ticked (removed when unticked) |
| `~/.config/kwinrc` (`[Compositing] AllowTearing`) | Apply on Allow tearing |
| Screen layout (through `kscreen-doctor`) | Apply on a second screen on/off |
| `~/.config/environment.d/90-gametune-shader-cache.conf` | Shader cache 12 GB (removed on "driver default"). Used after you log out and in. |
| NVIDIA shader cache folder (`~/.cache/nvidia/GLCache`) | Clear now (asks first, refused while CS2 runs) |
| `~/.local/share/gametune/logs/` | Stutter recorder logs (MangoHud CSV) |
| Steam `userdata/<id>/config/localconfig.vdf` (CS2 `LaunchOptions`) | Apply on launch options, only while Steam is closed. A `.gametune.bak` copy is made first. While Steam is open the text is copied to the clipboard instead. |

## Known limits

- Only NVIDIA GPUs show GPU details (uses `nvidia-smi`).
- The CPU governor is not kept after reboot. Your distro or power-profiles-daemon may change it again.
- Monitor and tearing settings need KDE Plasma 6 (`kscreen-doctor`, `kwriteconfig6`).
- Launch options go to the Steam account used most recently.
- The CS2 core lock only applies to the running game. Use the "Core lock" launch option to keep it.
- The shader cache size is set for the whole login (NVIDIA: if only one game sets it, other apps reset the cache and wipe it). Log out and in after changing it.
- MangoHud only logs while its HUD is shown, so the recorder shows a tiny FPS counter.
- The report's CPU/GPU values come from MangoHud sensors, which update a few times per second, not every frame.
- "RAM (about)" adds up each app's processes, so shared memory is counted more than once.

## Troubleshooting

| Problem | Fix |
|---|---|
| "Read-only: helper not installed" | Run the `sudo install …` step above. |
| X3D mode shows "not found" | No X3D CPU, or the `amd_x3d_vcache` driver is not loaded (kernel 6.13+). |
| Power profile shows "not found" | Start `power-profiles-daemon`: `sudo systemctl enable --now power-profiles-daemon`. |
| "Cancelled: password prompt closed" | Apply again and type your password. |
| Launch options "copied instead" | Steam was open. Paste in Steam: CS2 > Properties > Launch Options, or close Steam and Apply again. |
| Game won't start after a launch change | Turn that part off and Apply, or clear Launch Options in Steam. |
| Shader cache row says "Log out and back in" | The limit is saved but this login still has the old one. Log out and in. |
| "Last recording: none yet" after a match | Check that "Launch: stutter recorder" is on in Steam's Launch Options and that MangoHud is installed. |
