<!-- Made with Open Code (AI) for the world -->
# Building the system packages

This folder builds the four package files from the project files. The output is
written to `../packages/`.

## Requirements

- `dpkg-deb` (Debian / Ubuntu package)
- `rpmbuild` (Fedora package)
- `bsdtar` from libarchive (Arch package)
- `zstd`, `gzip`, `tar`, `python3` and `sha256sum`

Debian / Ubuntu:

```bash
sudo apt install dpkg-dev rpm libarchive-tools zstd python3
```

Fedora:

```bash
sudo dnf install dpkg rpm-build libarchive zstd python3
```

Arch Linux:

```bash
sudo pacman -S dpkg rpm-tools libarchive zstd python
```

## Build

```bash
./packaging/build.sh
```

The script stages the files in a temporary directory, does not install
anything on the build machine and replaces `../packages/` only after all four
packages were built successfully.

Optional tool overrides:

```bash
BSDTAR=/path/to/bsdtar RPMBUILD=/path/to/rpmbuild ./packaging/build.sh
```

## Output

```text
packages/
├── Autostart Manager Debian.deb
├── Autostart Manager Ubuntu.deb
├── Autostart Manager Fedora.rpm
├── Autostart Manager Arch.pkg.tar.zst
├── README.md
├── LICENSE
└── SHA256SUMS
```

The packages are unsigned. Sign them with your own repository key before
publishing them through a package repository.

## Version

The version comes from `autostart_manager/config.py` (`APP_VERSION`). Update
that constant, then rebuild all four packages.

## Package layout

| Path | Purpose |
| ---- | ------- |
| `/usr/bin/autostart` | command (symlink to the launcher) |
| `/usr/lib/autostart-manager/autostart` | launcher |
| `/usr/lib/autostart-manager/autostart_manager/` | Python package |
| `/usr/share/doc/autostart-manager/` | README, license, copyright |

The package has no maintainer scripts and no background service. The program
is started on demand.

## The "Made with Open Code (AI)" standard

This project belongs to a family of projects that are all released **for the
world**: made with **Open Code (AI)** and **@FriendlyHacker** as co-author (a
synonym). Every project in this family follows the same self-imposed
standard. That is why they are modular and can be combined with each other at
any time.
