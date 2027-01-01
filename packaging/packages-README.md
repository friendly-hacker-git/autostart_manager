<!-- Made with Open Code (AI) for the world -->
# Autostart Manager packages

| System | Package |
| ------ | ------- |
| Debian / Raspberry Pi OS | `Autostart_Manager_Debian.deb` |
| Ubuntu | `Autostart_Manager_Ubuntu.deb` |
| Fedora | `Autostart_Manager_Fedora.rpm` |
| Arch Linux | `Autostart_Manager_Arch.pkg.tar.zst` |

The files contain the same program. They are labelled separately so the
download choice is clear. Install only one of them.

## Install

Debian / Ubuntu:

```bash
sudo apt install "./Autostart_Manager_Debian.deb"
```

Fedora:

```bash
sudo dnf install "./Autostart_Manager_Fedora.rpm"
```

Arch Linux:

```bash
sudo pacman -U "Autostart_Manager_Arch.pkg.tar.zst"
```

Then run:

```bash
autostart
```

## Recommendation: turn off Plasma's session restore

On **KDE Plasma** we recommend turning **session restore**
("Sitzungswiederherstellung") off in **System Settings > Startup and Shutdown >
Desktop Session** (`Arbeitsflächen-Sitzung` -> **Start with an empty session** /
`Mit leerer Sitzung starten`). Otherwise Plasma's session restore can launch
programs that were open at logout a second time next to Autostart Manager's
entries (**double starts**).

The package prints this recommendation on fresh install, `sudo ./install.sh`
asks in the terminal when session restore is active, and the GTK window asks
once on first start (or via its **Session restore** button). You can run the
check and prompt anytime yourself:

```bash
autostart session-restore            # interactive prompt when active
autostart session-restore --disable  # turn session restore off now
autostart session-restore --enable   # restore Plasma's default
```

If session restore is turned off this way, the previous `ksmserverrc` is backed
up next to it as `ksmserverrc.autostart-manager.bak`.

## Remove

```bash
# Debian / Ubuntu
sudo apt remove autostart-manager

# Fedora
sudo dnf remove autostart-manager

# Arch Linux
sudo pacman -R autostart-manager
```

Removing the package does not delete autostart entries that were created
with the program. They belong to the user or to the system configuration.

## What the package installs

| Path | Purpose |
| ---- | ------- |
| `/usr/bin/autostart` | command |
| `/usr/lib/autostart-manager/` | Python program |
| `/usr/share/doc/autostart-manager/` | README, license, copyright |

The packages are unsigned. Sign them with your own repository key before
publishing them through a package repository.

## Source installation

Every distribution can also use the source installer:

```bash
sudo ./install.sh
```

Requires Python 3.6 or newer and GTK 3 with PyGObject (`python3` >= 3.6,
`python3-gi`, `gir1.2-gtk-3.0`; optional `systemd` or `cron` for entries).

Made with Open Code (AI) for the world.
