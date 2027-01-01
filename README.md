# Autostart Manager

Made with Open Code (AI) for the world

> **Status: Beta** - the core functions (listing, adding, editing,
> enabling/disabling, removing, health checks and the start modes) are
> complete and tested; broader hardware and distribution testing
> continues. Bug reports welcome, commits appreciated.


*This Program has* **NO COPYRIGHT** *protection and is* **FREE TO USE** *for*
*everyone!*
*Feel free to use it however you want!*

*But think of: Supporting* **this original** *and committing code to it for*
*making it better will make* **EVERYBODY** *profit.*
*To copy and improve this program just for yourself is fine too but egoistic.*


Do you come from Windows and know the autostart management function in the task manager
of Windows pro but miss it on Linux?
You want to check all the autostart programs loaded by your system to maybe even make it
bootup even faster?
Do you come from Linux and miss the autostart management tool from KDE on another Linux
distribution or Linux system without KDE?
Do you want to setup a Linux server headless (so without a GUI but with terminal only) and
don't know how to configure your autostart programs? Do you maybe especially have problems
with this on your RaspberryPi?

You search the internet and find a lot of annoying workarounds that work but are not beginner
friendly or don't even work at all?


Well, search no longer!
This tool makes things easy for you and can be used even by beginners!
*Even by those who do their first steps into headless builds and their own Linux servers!*



The program is written in Python 3 with the standard library only. It
needs no web server, no desktop environment and no extra Python packages.

## Language

Version 1.0 is **English-only by project decision**. English is also the
fallback language for a future translation layer.

## Features

- List every autostart entry from all supported mechanisms in one table.
- **GTK desktop interface (new, 1.4.0)** - see the next section.
- **Search bars in the desktop interface (new, 1.5.0):** one above the
  entry list (filters by name, command or mechanism) and one inside the
  installed-program picker.
- **Double-start protection (new, 1.5.0):** adding a program that already
  has an enabled autostart entry (for example the app's own one) asks for
  confirmation first, and the health check lists such pairs.
- **Edit existing entries (new, 1.6.0):** the desktop window has an
  "Edit" button that opens the add form PREFILLED (command, name,
  arguments, mechanism, start mode) - saving rewrites the entry, and a
  previously disabled entry stays disabled. In the terminal:
  `edit [ID]` with `--name`, `--args`, `--mode`, `--mechanism`,
  `--workdir`, `--yes`. No more remove-and-re-add.
- **Enforced window behaviour (new, 1.6.0):** "Start minimized" now
  really minimizes - like Windows. On KDE (KWin, X11 AND Wayland) the
  launch helper loads a small window-manager script over D-Bus that
  minimizes the app's Windows the moment they appear - no external tool,
  no manual extra arguments. Details in the start modes table below.
- **Fixed in 1.6.1 (packages):** the launch helper lost its executable
  bit inside the packages, so every "start mode" entry died with
  "Permission denied" at login - minimized starts seemed to "never
  work". The packages now ship it executable again.
- **Fixed in 1.6.1 (removing external entries):** removing an EXTERNAL
  entry only renamed its file away. On systemd desktops the
  xdg-autostart generator and Plasma's ksmserver started the renamed
  file anyway (a "removed" RustDesk entry kept starting at every login,
  even twice). Removed entries now get `Hidden=true` written into the
  backup - that switches them off for BOTH starters - and every scan
  defuses leftovers from older versions the same way.
- **Fixed in 1.6.2 (RustDesk minimized autostart):** "Start minimized"
  appended `rustdesk --tray`. RustDesk's `--tray` flag does not open a
  minimized window - it starts only the tray icon as a companion to an
  already running server daemon, so no connection server started and
  incoming connections failed until you clicked "Open" in the tray menu.
  RustDesk now starts normally (without `--tray`) and the window enforcer
  minimizes its window on KDE, so remote access works right after login.
  The KWin enforcer also keeps windows minimized for the whole one-minute
  watch window after login (desktop, session restore or the app itself can
  re-activate and un-minimize a window several seconds into startup). Once
  that one-minute window ends, the enforcer unloads itself and leaves your
  windows alone, so opening the app manually afterwards always works.
- Add a program or script with a guided wizard.
- Pick an installed program from the application menu or from `PATH`.
- Enable, disable and remove entries (with confirmation).
- Check targets for missing programs, broken symlinks, missing shebangs,
  non-executable files and duplicate entries.
- Warn at startup when entries are broken.
- Colored terminal UI with boxes, tables, step messages and a progress bar.
- Works as a normal user for login autostart and with `sudo` for system-wide
  autostart.

## Desktop interface (new, 1.4.0)

Linux Mint XFCE and other desktops ship without any autostart GUI - the
Autostart Manager now fills that gap:

    autostart --gui          (or the "Autostart Manager" menu entry)

- **User view (default, no admin password):** manages the login account's
  own autostart - desktop entries, systemd user services and the user's
  cron. This is what the menu entry starts.
- **System view:** the "System view (admin)" button elevates the window
  through `pkexec` (the display environment is handed over, so the root
  window opens reliably). It shows the whole machine: systemd system
  services, rc.local and init.d next to the desktop user's login entries,
  and the add dialog offers the "Run as" list there.
- Add dialog: program path with a file browser, installed-program picker
  (with its own search bar, new in 1.5.0), display name, arguments,
  mechanism, start mode (desktop mechanism) and - in the system view -
  the run-as account list.
- Entry list with a live search bar (new, 1.5.0) that filters by name,
  command or mechanism; the status line shows how many entries are
  filtered away.
- The menu entry now starts the GUI (before: a terminal with sudo); the
  terminal interface stays fully available as `autostart` in any shell.

## Start modes for GUI applications (new, 1.2.0)

Desktop (XDG) entries can start an application in one of three modes -
`add --mode normal|minimized|headless` or the guided `add` asks for it:

| Mode | Behaviour |
| --- | --- |
| `normal` | The application starts exactly as always. |
| `minimized` | The application starts out of sight - the way Windows treats "start minimized": a window is created but goes straight to the taskbar/dock. **Enforced (new, 1.6.0):** on KDE (KWin, X11 and Wayland) the launch helper minimizes the app's Windows through the window manager itself - no external tool needed. Apps with their own start-hidden flag still get it appended (Signal `--start-in-tray`, Telegram `-startintray`, Nextcloud `--background`) AND the enforcer watches on top, so a flag the app ignores at autostart cannot open a window. RustDesk is intentionally NOT given `--tray` (that flag skips starting the connection server) - it starts normally and its window is minimized by the enforcer (fixed in 1.6.2). Other desktops: `xdotool`/`wmctrl` (X11) or `kdotool` (KDE Wayland), when installed; on non-KDE Wayland only the app's own flag can work (technical limit of Wayland). |
| `headless` | The application runs WITHOUT showing any window: inside a virtual X server (`xvfb-run`, when Xvfb is installed - the program itself runs completely normal on an invisible display). Without Xvfb its Windows are unmapped right after they appear (best effort via xdotool); as a last fallback the app's own start-hidden flag is used (tray only). |

Notes:
- These modes ONLY apply to entries the Autostart Manager starts at login.
  Starting the same application MANUALLY is never touched. On KDE, minimized
  windows are guarded against re-activation for one minute after launch and
  left alone after that (when the enforcer unloads itself).
- The mode lives in the entry itself: the Exec line calls the shipped
  `launch` helper (`/usr/lib/autostart-manager/launch`) with the mode flag;
  the manager unwraps it again for editing, analysis and display.
- Start modes work with the desktop (XDG) mechanism only - cron/systemd
  entries have no login GUI session, so the flag is rejected there.
- **Fixed in 1.4.0:** the mode question now comes AFTER the mechanism
  selection, so it also appears when you switch the mechanism to the
  desktop autostart (before, root sessions with a systemd default never
  showed it). Every non-desktop mechanism now prints a visible note that
  the modes exist and need the login session, and the summary always
  shows the chosen mode.
- **Recommendation: turn off Plasma's session restore ("Sitzungswiederherstellung")**
  (we recommend **disabling** it in System Settings, because otherwise
  programs can be started twice): Plasma's own session restore (`ksmserver` /
  `plasma-fallback-session-restore`) also starts applications that were open
  when you logged out - independently of autostart and of the Autostart
  Manager. Because Plasma does not recognise Autostart Manager's
  `autostart-manager-*.desktop` launch-wrapper entries as already started, it
  can launch second copies alongside Autostart Manager's entries. To avoid
  these double starts, we recommend turning session restore off in
  **System Settings > Startup and Shutdown > Desktop Session**
  (`Arbeitsflächen-Sitzung` / `Sitzungswiederherstellung`, option **Mit leerer
  Sitzung starten** = *Start with an empty session*, config `loginMode=emptySession`
  in `~/.config/ksmserverrc`). Autostart Manager also reminds you and offers
  to apply this setting automatically (or keep session restore despite possible
  double starts):
  - **Installing from source (`sudo ./install.sh`):** the interactive **TUI**
    prompts during installation when session restore is currently active
    (non-interactive runs only print the recommendation and never touch your
    settings).
  - **Packages (`.deb` / `.rpm` / `.pkg.tar.zst`):** the package prints the
    recommendation on fresh install without touching settings; afterwards you
    are asked **once per user** on the first interactive TUI start
    (`autostart` in a terminal) or first **GTK window** start (when session
    restore is active and no answer was given yet). Choosing to keep it is
    remembered, so you are never nagged again.
  - **Anytime manually:** run `autostart session-restore` (interactive TUI
    prompt; `--disable` turns it off immediately, `--enable` restores Plasma's
    default, `--status` shows the state) or use the **Session restore** button
    in the GTK window. Disabling writes `loginMode=emptySession` and keeps a
    backup as `ksmserverrc.autostart-manager.bak` next to `ksmserverrc`
    (ownership and other settings are preserved).
- **Improved in 1.5.0 (RustDesk case):** on KDE Wayland, `xdotool` and
  `wmctrl` cannot work at all - for apps with their own start-hidden flag
  (see table above) the flag is used instead, so `minimized` now really
  minimizes them. Flatpak Windows never belong to the `flatpak` process,
  so generic window searches now follow child processes and match the
  app id. A double start (the app's own autostart entry plus one created
  here) is warned about when adding and reported by the health check.

## Run as root or as user (new, 1.3.0)

When the program itself runs with root permissions (started through
`sudo`/`pkexec`) and at least one human login account exists, the add wizard
asks one question up front: **RUN AS** - as a numbered LIST of the known
accounts on the machine (new in 1.4.0): root first, then every human login
account; any other existing user name can still be typed.

| Choice | Meaning |
| --- | --- |
| `root` | The entry belongs to the system: administrator rights, starts at BOOT (systemd system unit, rc.local, init.d or root cron). |
| `<user name>` | The entry belongs to that account: normal rights, starts at LOGIN (desktop autostart, systemd user unit or the user's cron). |

- The same list appears in the GUI add dialog of the system view
  ("Run as" dropdown, root preselected).
- The choice only picks the matching default mechanism - the mechanism
  selection stays exactly as before and can still be changed afterwards.
- Non-interactive use: `autostart add /path/to/script --run-as root`,
  `--run-as user` (the detected account) or `--run-as <name>`; the same flag
  exists for `pick`.
- Root mechanisms (systemd system, rc.local, init.d) reject a user target
  with a clear error - user entries always use a login-time mechanism.
- The summary and the entry display show who runs the entry ("Run as").
- A normal user run never sees the question: without root the entry is the
  user's own anyway.

## Supported mechanisms

| Mechanism | Scope | Typical use |
| --------- | ----- | ----------- |
| Desktop autostart (`~/.config/autostart`) | user | KDE, GNOME, XFCE, LXDE login |
| systemd system service | system | boot on Debian / Raspberry Pi OS |
| systemd user service | user | login, or boot with lingering enabled |
| cron `@reboot` | user | simple boot jobs when cron is installed |
| `/etc/rc.local` | system | classic Raspberry Pi method |
| `/etc/init.d` + `update-rc.d` | system | legacy SysV systems |

The program chooses a sensible default automatically:

1. root with systemd → systemd system service
2. graphical session → desktop autostart
3. `crontab` available → `@reboot` cron line
4. systemd → systemd user service
5. root without systemd → `rc.local`, then `init.d`
6. final fallback → desktop autostart

When you run it with `sudo` from a normal account, user entries are created
for that account, not for root.

## Requirements

- Debian, Raspberry Pi OS or a compatible distribution
- Python 3.6 or newer
- at least one of: systemd, cron, `/etc/rc.local`, SysV init
- `sudo` or `runuser` when root must act as another user
- For the GTK window: `python3-gi` and `gir1.2-gtk-3.0`
  (`python3-gobject` + `gtk3` on Fedora/Arch). The packages pull these
  in automatically; the terminal interface runs without them.

`autostart check` reports which mechanisms are available.

## Installation

### From source

Extract the downloaded project folder, open a terminal in it and run:

```bash
sudo ./install.sh
```

Since version 1.1.0 the installation also places a menu shortcut
(`/usr/local/share/applications/autostart-manager.desktop`) that opens the
terminal interface with `sudo`.

The default installation prefix is `/usr/local`:

```text
/usr/local/bin/autostart                         -> launcher
/usr/local/lib/autostart-manager/autostart       -> program
/usr/local/lib/autostart-manager/autostart_manager/
/usr/local/share/doc/autostart-manager/          -> README, LICENSE
```

To install under `/usr` instead:

```bash
sudo PREFIX=/usr ./install.sh
```

To uninstall:

```bash
sudo ./install.sh --uninstall
```

User autostart entries are never touched by the uninstaller.

### System packages

The `packages/` folder contains ready packages for Debian, Raspberry Pi OS,
Ubuntu, Fedora and Arch Linux:

```bash
sudo apt install "./Autostart Manager Debian.deb"        # Debian / Raspberry Pi OS
sudo apt install "./Autostart Manager Ubuntu.deb"        # Ubuntu
sudo dnf install "./Autostart Manager Fedora.rpm"        # Fedora
sudo pacman -U "Autostart Manager Arch.pkg.tar.zst"      # Arch Linux
```

The packages install `/usr/bin/autostart` and the files under
`/usr/lib/autostart-manager` and `/usr/share/doc/autostart-manager`.

## Usage

```bash
autostart --gui        # GTK window (new, 1.4.0) - also the menu entry
autostart              # interactive terminal shell
```

Without arguments the interactive shell starts. Type `help` to see all
commands, or run a command directly:

```bash
autostart list
autostart list --all
autostart list --json
autostart add
autostart add ~/bin/backup.sh --name "Nightly backup" --mechanism=cron --yes
autostart add --mode=minimized firefox        # start mode (desktop entries)
autostart pick
autostart show <id>
autostart enable <id>
autostart disable <id>
autostart remove <id>
autostart check
autostart about
```

### Commands

| Command | What it does |
| ------- | ------------ |
| `--gui` / `gui` | Open the GTK desktop interface (new, 1.4.0). |
| `list` | Show all entries. `--all` also shows external system entries. |
| `list --json` | Machine-readable list for scripts. |
| `add [PATH]` | Guided add wizard. Options: `--name`, `--args`, `--mechanism`, `--yes`. |
| `edit [ID]` | Edit an entry: `--name`, `--args`, `--mode`, `--mechanism`, `--workdir`, `--yes` (new, 1.6.0). |
| `pick` | Choose from installed programs. |
| `show ID` | Show details and health issues of one entry. |
| `enable ID` | Enable a disabled entry. |
| `disable ID` | Disable an entry without deleting it. |
| `remove ID` | Remove a managed entry, or safely disable an external one. |
| `check` | Check all targets and links. Exit code 1 on errors. |
| `help` | Command overview. |
| `about` | Version, author and license. |
| `quit` | Leave the interactive shell. |

IDs are short and stable for a given file or unit. You may also use the
number shown in the list, or an unambiguous ID prefix.

## Safety rules

- The program never silently deletes files it did not create.
- External desktop entries are moved to
  `<name>.desktop.disabled-by-autostart-manager-<timestamp>`.
- External cron and `rc.local` lines are commented out instead of deleted.
- External systemd units are disabled, not removed.
- External `/etc/init.d` scripts are left in place.
- Removal of a managed entry asks for confirmation in the interactive shell.
- `remove --yes` is available for scripts and package automation.
- `systemd-user` entries warn when lingering is disabled, because they then
  start at login instead of at boot. Enable it with:

  ```bash
  sudo loginctl enable-linger <user>
  ```

## Configuration for tests

All paths and tools can be overridden with environment variables. This is
used by the unit tests and is useful for a sandbox:

```text
AUTOSTART_HOME, AUTOSTART_ETC, AUTOSTART_VAR,
AUTOSTART_CRONTAB, AUTOSTART_SYSTEMCTL, AUTOSTART_LOGINCTL,
AUTOSTART_RCD, AUTOSTART_SUDO, AUTOSTART_RUNUSER,
AUTOSTART_FLATPAK, AUTOSTART_SNAP, AUTOSTART_SERVICE,
AUTOSTART_EUID, AUTOSTART_USER, AUTOSTART_INVOKING_USER,
AUTOSTART_SUDO_USER, AUTOSTART_SYSTEMD,
AUTOSTART_NO_ANIM, AUTOSTART_DEBUG
```

The test suite runs without root and without touching the real system:

```bash
python3 -m unittest discover -s tests -v
```

## Project layout

```text
Autostart_Manager/
├── autostart                     # executable launcher
├── autostart_manager/            # Python package
│   ├── app.py                    # commands and interactive shell
│   ├── backends.py               # XDG, systemd, cron, rc.local, init.d
│   ├── config.py                 # paths, users, process helpers
│   ├── model.py                  # command analysis and health checks
│   ├── programs.py               # installed-program discovery
│   ├── sysinfo.py                # host and session information
│   └── ui.py                     # ANSI terminal interface
├── install.sh                    # source installer
├── packaging/                    # package builds (deb/rpm/arch)
├── packages/                     # ready-to-install packages
├── tests/                        # unittest suite
└── project_infos/                # README, LICENSE, preview
```

## The "Made with Open Code (AI)" standard

Projects by author **Open Code (AI)** with co-author **@FriendlyHacker**
follow this self-imposed standardized norm and are therefore easily
combinable:

- Every source file starts with the line
  `Made with Open Code (AI) for the world`.
- The UI is English in 1.0 (project decision); English is the fallback.
- Every project ships a `project_infos/` folder with README, license and a
  standalone `_preview.html`.
- Everything is released under CC0 1.0 – freely usable, no copyright
  reservations on our part.
- The projects use the same careful, beginner-friendly structure.

This project is a terminal tool, so it uses the shared project standard for
documentation, branding, preview and license, but does not need the web CSS
or translation system of the browser projects.

## License

This project is released under **CC0 1.0 Universal** – no copyright, free of
charge. See `LICENSE`.

**Co-author:** @FriendlyHacker (a synonym). Created together with
Open Code (AI) for the world – no copyright reservations on our part.

Made with Open Code (AI) for the world.
