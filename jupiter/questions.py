"""What both phase 1s ask from the live ISO, and what makes an answer valid.

Arch's (jupiter/arch/phase1.py) and NixOS's (jupiter/nixos/phase1.py) ask
the same questions in the same order (ask_all); only the hostname's default
and what makes a locale valid differ. What an answer implies beyond itself
(the X layout of a keymap, the country of a time zone) is worked out here
too.
"""

import getpass
import pwd
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

from . import disks, secureboot
from .common import output

HOSTNAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
USERNAME = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
# The account greetd's package makes for the login screen, which keeps a
# user of that name instead: the login screen would run as them.
RESERVED = {"greeter"}
# kbd-model-map's columns after the keymap: NixOS's settings.json names
# them so, Arch's vconsole.conf as XKBLAYOUT and so on.
XKB = ("layout", "model", "variant", "options")


@dataclass(frozen=True)
class Answers:
    """What phase 1 asked, and the firmware's Secure Boot state it told."""

    keymap: str
    firmware: str  # secureboot.state(): whether keys can be enrolled now
    disk: str
    encrypt: bool
    passphrase: str  # the disk's; empty unencrypted
    data: list[disks.DataDisk]
    hostname: str
    user: str
    passwords: dict[str, str]  # the user's and root's
    timezone: str
    locale: str


def ask_all(hostname: str, is_locale: Callable[[str], object]) -> Answers:
    """Phase 1's questions, the erasing confirmed last (SystemExit if not).

    The keymap is asked first and loaded at once, so the passphrase and the
    passwords are typed in the layout they will be asked in at boot.
    """
    keymap = ask("Keymap", "us", listed("localectl", "list-keymaps"))
    # The console's own, for the passwords below: as typed at boot. Not a
    # console (over SSH, a serial line), characters arrive as they are.
    subprocess.run(["loadkeys", keymap], check=False, capture_output=True)
    firmware = secureboot.state(disks.EFI / "efivars")
    if firmware == "none":
        print(secureboot.NO_SECURE_BOOT_HELP)
    elif firmware != "setup":
        print(secureboot.SETUP_MODE_HELP)
    found = disks.close_leftovers(disks.devices())
    disk = disks.choose_disk(found)
    encrypt = yes(f"Encrypt {disk}? [Y/n] ", default=True)
    passphrase = new_password("the disk", "Passphrase") if encrypt else ""
    data = disks.choose_data_disks(found, disk) if encrypt else []
    hostname = ask("Hostname", hostname, HOSTNAME.fullmatch)
    user = ask("Username", "", is_new_user)
    passwords = {user: new_password(user), "root": new_password("root")}
    zones = listed("timedatectl", "list-timezones")
    timezone = ask("Time zone", "UTC", zones)
    locale = ask("Locale", "en_US.UTF-8", is_locale)
    if not yes(f"Erase everything on {disk}? [y/N] ", default=False):
        raise SystemExit("Nothing was changed.")
    return Answers(
        keymap=keymap, firmware=firmware, disk=disk, encrypt=encrypt,
        passphrase=passphrase, data=data, hostname=hostname, user=user,
        passwords=passwords, timezone=timezone, locale=locale,
    )  # fmt: skip


def ask(question: str, default: str, valid: Callable[[str], object]) -> str:
    """Ask until the answer, or Enter for the default, is valid."""
    prompt = f"{question} [{default}]: " if default else f"{question}: "
    while True:
        answer = input(prompt).strip() or default
        if valid(answer):
            return answer
        print(f"{answer!r} is not a valid {question.lower()}.")


def yes(question: str, default: bool) -> bool:
    """A yes or no; Enter takes the default."""
    answer = input(question).strip().lower()
    return answer.startswith("y") if answer else default


def new_password(user: str, kind: str = "Password") -> str:
    """A password typed twice, not echoed."""
    while True:
        password = getpass.getpass(f"{kind} for {user}: ")
        if password and password == getpass.getpass("Repeat it: "):
            return password
        print(f"The {kind.lower()}s were empty or did not match.")


def is_new_user(name: str) -> bool:
    """A valid user name the live system does not have already."""
    taken = {entry.pw_name for entry in pwd.getpwall()} | RESERVED
    return bool(USERNAME.fullmatch(name)) and name not in taken


def listed(*command: str) -> Callable[[str], bool]:
    """Whether an answer is one of the words a command lists."""
    return set(output(*command).split()).__contains__


def keyboard(keymap: str, table: str) -> dict[str, str]:
    """The X layout for a console keymap, from systemd's kbd-model-map, as
    localectl set-keymap finds it: the desktop and the login screen type in
    the layout the passphrase was typed in."""
    for line in table.splitlines():
        fields = line.split()
        if fields[:1] == [keymap]:
            values = zip(XKB, fields[1:5], strict=False)
            return {name: value for name, value in values if value != "-"}
    return {}


def country(timezone: str, table: str) -> str | None:
    """The country of a time zone, from tzdata's zone.tab, whose Wi-Fi
    rules apply."""
    for line in table.splitlines():
        fields = line.split("\t")
        if len(fields) > 2 and fields[2] == timezone:
            return fields[0]
    return None
