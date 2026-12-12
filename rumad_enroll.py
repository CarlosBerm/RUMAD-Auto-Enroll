#!/usr/bin/env python3
"""
rumad_enroll.py - Automatic course enrollment (matricula) for UPR Mayaguez.

Connects to rumad.uprm.edu over SSH (the same thing PuTTY does), logs in as
"estudiante", opens "Seleccion de Secciones (Matricula)", enters your personal
info, picks the semester and does "Alta" (enroll) for every course you list,
trying backup sections if the first one doesn't work.

Usage examples (see README.md for details):
    python rumad_enroll.py --setup                      # save your login info once
    python rumad_enroll.py -s 2 -c INGL3101:010 -c MATE3031:001,002,040
    python rumad_enroll.py -s 1 -f courses.txt --start-at "2026-11-20 06:59" --retries 30
"""

import argparse
import base64
import datetime as dt
import getpass
import hashlib
import json
import os
import re
import shutil
import socket
import stat
import sys
import time
import unicodedata

try:
    import paramiko
    import pyte
except ImportError as e:
    print(f"Missing library / Falta una librería: {e}")
    print(f"Python: {sys.executable}")
    if getattr(sys, "frozen", False):
        print("This app was built wrong. Please report it. / La app se construyó mal. Repórtalo.")
        sys.exit(1)
    print("Did you activate the virtual environment first? / ¿Activaste el ambiente virtual (venv) primero?")
    print("  Mac:     source .venv/bin/activate")
    print("  Windows: .venv\\Scripts\\activate")
    print("Then / Luego: pip install -r requirements.txt   (README.md, '1. One-time setup')")
    sys.exit(1)

if int(paramiko.__version__.split(".")[0]) >= 4:
    print(f"paramiko {paramiko.__version__} is too new for RUMAD / es muy nuevo para RUMAD.")
    print("Fix / Arreglo:  pip install -r requirements.txt")
    sys.exit(1)

HOST = "rumad.uprm.edu"
PORT = 22
LOGIN_USER = "estudiante"
# RUMAD's SSH host key fingerprint(s). The program refuses to send anything to
# a server that doesn't have one of these keys, so a fake "RUMAD" (for example
# on a hijacked Wi-Fi network) can't collect anyone's personal info.
# If RUMAD ever changes its key, check the new one (PuTTY shows it the first
# time you connect, and so does `ssh estudiante@rumad.uprm.edu`) and add it here.
RUMAD_HOST_KEYS = {
    "SHA256:WsK15iIwIHek0BOwQ7ofG9iayZrXBgRXWMQURSaxUAY",  # ssh-rsa 2048, checked 2026-12-12
}
COLS, ROWS = 80, 24
# --start-at is read as Puerto Rico time (AST). Puerto Rico has no daylight saving.
PR_TZ = dt.timezone(dt.timedelta(hours=-4), "AST")
# Where courses.txt and the logs are saved. When built into an app with
# PyInstaller (see .github/workflows/build.yml), __file__ points inside a temp
# folder that is deleted on exit, so use the folder the app itself is in.
FROZEN = getattr(sys, "frozen", False)
HERE = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))


def private_dir():
    """Per-user folder for the saved login info. Unlike Documents, Desktop or the
    app's own folder, it is not synced to OneDrive / iCloud by default."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "RUMAD-Auto-Enroll")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/RUMAD-Auto-Enroll")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "rumad-auto-enroll")


DEFAULT_CREDS = os.path.join(private_dir(), "credentials.json")
OLD_CREDS = os.path.join(HERE, "credentials.json")  # where older versions saved it

CRED_FIELDS = ("student_id", "access_code", "ssn_last4", "birth_date")

# --------------------------------------------------------------------------- #
# Language: every message the user sees, in English and Spanish, lives in
# messages.py (next to this script).
# --------------------------------------------------------------------------- #
from messages import MSG  # noqa: E402

LANG = "en"  # set in main() from --lang, credentials.json, or by asking


def t(key, **kw):
    """The message `key` in the chosen language, with {placeholders} filled in."""
    return MSG[key][0 if LANG == "en" else 1].format(**kw)


def is_yes(answer):
    return answer.strip().lower() in ("y", "yes", "s", "si", "sí")


def is_no(answer):
    return answer.strip().lower() in ("n", "no")


def semesters():
    return {n: t(f"sem{n}") for n in ("1", "2", "3", "4")}


SEMESTERS = ("1", "2", "3", "4")


def ask_language():
    print("\nChoose a language / Escoge un idioma:")
    print("  1 = English")
    print("  2 = Español")
    while True:
        a = norm(input("> ").strip())
        if a in ("1", "EN", "ENGLISH", "INGLES"):
            return "en"
        if a in ("2", "ES", "SPANISH", "ESPANOL"):
            return "es"
        print("  Type 1 or 2 / Escribe 1 o 2.")


def saved_language(path):
    try:
        with open(path) as f:
            lang = json.load(f).get("language")
        return lang if lang in ("en", "es") else None
    except (OSError, ValueError, AttributeError):
        return None


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def norm(text):
    """Uppercase, strip accents. Used so 'Opción' matches 'OPCION'."""
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c)).upper()


def squash(text):
    """Remove all whitespace: 'HUMA 3112' -> 'HUMA3112'."""
    return re.sub(r"\s+", "", text)


class EnrollError(Exception):
    pass


class TooEarly(Exception):
    """RUMAD said the student's enrollment turn hasn't started. Retrying won't help."""

    def __init__(self, when):
        super().__init__(when)
        self.when = when  # aware datetime in Puerto Rico time, or None if unreadable


SPANISH_MONTHS = ("ENE", "FEB", "MAR", "ABR", "MAY", "JUN", "JUL", "AGO", "SEP", "OCT", "NOV", "DIC")


def turn_time(screen):
    """'... ADELANTADO AL DIA O LA HORA ASIGNADA 30/NOV/2026 11:30 AM' -> datetime (AST)."""
    m = re.search(r"ADELANTADO.*?(\d{1,2})/([A-Z]{3})/(\d{4})\s+(\d{1,2}):(\d{2})\s*([AP])", screen, re.S)
    if not m or m.group(2) not in SPANISH_MONTHS:
        return None
    day, mon, year, hour, minute, ampm = m.groups()
    hour = int(hour) % 12 + (12 if ampm == "P" else 0)
    return dt.datetime(int(year), SPANISH_MONTHS.index(mon) + 1, int(day), hour, int(minute), tzinfo=PR_TZ)


class UserCancelled(Exception):
    """The user answered "no" at the checkpoint."""


# What a dropped or refused connection can raise. paramiko sometimes lets a bare
# EOFError through when the server hangs up during the handshake.
CONNECTION_ERRORS = (EnrollError, paramiko.SSHException, OSError, EOFError)


# --------------------------------------------------------------------------- #
# Credentials
# --------------------------------------------------------------------------- #
def ask_digits(label, length=None, secret=False):
    while True:
        value = (getpass.getpass if secret else input)(f"{label}: ").strip()
        value = re.sub(r"[\s/\-]", "", value)  # RUMAD wants no spaces/slashes/dashes
        if not value.isdigit():
            print(t("only_digits"))
            continue
        if length and len(value) != length:
            print(t("exact_digits", n=length))
            continue
        return value


def prompt_credentials():
    print(t("enter_info"))
    return {
        "language": LANG,
        "student_id": ask_digits(t("ask_id"), 9),
        "access_code": ask_digits(t("ask_code"), secret=True),
        "ssn_last4": ask_digits(t("ask_ssn"), 4, secret=True),
        "birth_date": ask_digits(t("ask_dob"), 8),
    }


def private_open(path):
    """Open `path` for writing so that only you can read it, from the very first
    moment (not created readable and locked afterwards)."""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)  # if it already existed
    except OSError:
        pass
    return os.fdopen(fd, "w", encoding="utf-8")


def move_old_credentials():
    """Older versions saved credentials.json next to the script/app. Move it to
    the private folder (bilingual: the language isn't known yet)."""
    if not os.path.exists(OLD_CREDS) or os.path.abspath(OLD_CREDS) == os.path.abspath(DEFAULT_CREDS):
        return
    if os.path.exists(DEFAULT_CREDS):
        print(f"Note / Nota: {OLD_CREDS} is an old copy of your login info and can be deleted.")
        print(f"             Es una copia vieja de tu información y se puede borrar.")
        return
    try:
        os.makedirs(os.path.dirname(DEFAULT_CREDS), mode=0o700, exist_ok=True)
        shutil.move(OLD_CREDS, DEFAULT_CREDS)
        os.chmod(DEFAULT_CREDS, stat.S_IRUSR | stat.S_IWUSR)
        print(f"Moved your saved login info to / Se movió tu información guardada a:\n  {DEFAULT_CREDS}")
    except OSError as e:
        print(f"Could not move / No se pudo mover {OLD_CREDS}: {e}")


def save_credentials(creds, path, quiet=False):
    with private_open(path) as f:
        json.dump(creds, f, indent=2)
    if not quiet:
        print(t("saved", path=path))


def load_credentials(path):
    if not os.path.exists(path):
        print(t("no_saved", path=path))
        creds = prompt_credentials()
        if is_yes(input(t("save_q"))):
            save_credentials(creds, path)
        return creds
    with open(path) as f:
        creds = json.load(f)
    missing = set(CRED_FIELDS) - set(creds)
    if missing:
        raise SystemExit(t("creds_missing", path=path, fields=", ".join(sorted(missing))))
    return creds


# --------------------------------------------------------------------------- #
# Courses
# --------------------------------------------------------------------------- #
def parse_course(spec):
    """'HUMA3112:001D,001F' -> ('HUMA3112', ['001D', '001F'])"""
    spec = spec.strip().upper()
    if not spec or spec.startswith("#"):
        return None
    if ":" in spec:
        code, secs = spec.split(":", 1)
    else:
        parts = spec.split()
        code, secs = parts[0], ",".join(parts[1:])
    code = squash(code)
    sections = [s.strip() for s in re.split(r"[,\s]+", secs) if s.strip()]
    if not re.fullmatch(r"[A-Z]{4}\d{4}", code):
        raise SystemExit(t("bad_code", code=code))
    if not sections:
        raise SystemExit(t("no_section", code=code))
    return code, sections


def read_courses_file(path):
    courses = []
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            c = parse_course(line.split("#", 1)[0])
            if c:
                courses.append(c)
    return courses


# --------------------------------------------------------------------------- #
# Terminal session
# --------------------------------------------------------------------------- #
class Rumad:
    def __init__(self, secrets, log_path=None, verbose=False):
        self.screen = pyte.Screen(COLS, ROWS)
        self.stream = pyte.Stream(self.screen)
        self.secrets = [s for s in secrets if s]
        self.log = None
        if log_path:  # screens are masked, but still only readable by you
            fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            self.log = os.fdopen(fd, "a", encoding="utf-8")
        self.verbose = verbose
        self.transport = None
        self.chan = None
        self.turn_msg = None  # RUMAD's "not your turn yet" text, if it ever showed up

    # ---- connection -------------------------------------------------------
    def connect(self):
        sock = socket.create_connection((HOST, PORT), timeout=20)
        tr = paramiko.Transport(sock)
        self.transport = tr  # set right away so close() cleans up failed attempts too
        tr.start_client(timeout=20)
        self.check_host_key(tr.get_remote_server_key())
        # RUMAD's "password" is blank. Send it as the very first auth request:
        # RUMAD's OpenVMS server hangs up if we probe with "none" first (that
        # was the old login bug), so "none" is never tried.
        # Remember why each attempt failed so the error message is useful.
        notes = []

        def blank_answers(title, instructions, prompts):
            notes.append(f"keyboard-interactive prompts: {[p[0] for p in prompts]}")
            return [""] * len(prompts)

        for name, attempt in (
            ("password", lambda: tr.auth_password(LOGIN_USER, "")),
            ("keyboard-interactive", lambda: tr.auth_interactive(LOGIN_USER, blank_answers)),
        ):
            if not tr.is_active():
                notes.append(f"{name}: skipped, server closed the connection")
                break
            try:
                attempt()
            except paramiko.BadAuthenticationType as e:
                notes.append(f"{name}: not allowed (server allows {e.allowed_types})")
            except paramiko.SSHException as e:
                notes.append(f"{name}: {type(e).__name__}: {e}")
            if tr.is_authenticated():
                break
        if not tr.is_authenticated():
            details = "\n    ".join(notes)
            raise EnrollError(t("login_failed", version=tr.remote_version, details=details))
        self.chan = tr.open_session(timeout=20)
        self.chan.get_pty(term="xterm", width=COLS, height=ROWS)
        self.chan.invoke_shell()
        self.chan.settimeout(0.0)

    def check_host_key(self, key):
        """Stop, before anything is sent, unless the server really is RUMAD."""
        fp = "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")
        if fp not in RUMAD_HOST_KEYS:
            # SystemExit, not EnrollError: this must never be retried quietly.
            raise SystemExit(t("bad_host_key", host=HOST, fp=f"{key.get_name()} {fp}"))

    def close(self):
        try:
            if self.chan:
                self.chan.close()
            if self.transport:
                self.transport.close()
        finally:
            if self.log:
                self.log.close()

    # ---- screen I/O -------------------------------------------------------
    def _pump(self, wait=0.2):
        """Read whatever the server sent and feed it into the virtual screen."""
        got = False
        end = time.time() + wait
        while time.time() < end:
            if self.chan.recv_ready():
                data = self.chan.recv(65536)
                if not data:
                    break
                try:
                    text = data.decode("utf-8")
                except UnicodeDecodeError:
                    text = data.decode("latin-1")  # RUMAD (OpenVMS) sends Ó as one Latin-1 byte
                self.stream.feed(text)
                got = True
                self.watch_for_turn_msg(text)
            elif self.chan.exit_status_ready() or self.chan.closed:
                # Keep RUMAD's goodbye message: it says why it hung up.
                self.dump("CONNECTION CLOSED - last screen")
                if self.turn_msg:
                    raise TooEarly(turn_time(self.turn_msg))
                lines = [l.strip() for l in self.mask(self.text()).splitlines() if l.strip()]
                raise EnrollError(t("conn_closed", screen="\n".join("      " + l for l in lines[-6:])))
            else:
                time.sleep(0.05)
        return got

    def watch_for_turn_msg(self, raw):
        """RUMAD shows "Estudiante adelantado al DIA o la HORA asignada <date> <time>",
        then clears the screen and logs you out, sometimes in the same burst of data.
        So look at the raw data too, not just the final screen, and remember it."""
        if self.turn_msg:
            return
        plain = norm(re.sub(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b.", " ", raw))
        for candidate in (plain, self.ntext()):
            if re.search(r"ADELANTADO", candidate):
                self.turn_msg = candidate
                self.dump("NOT YOUR TURN YET (adelantado)")
                return

    def text(self):
        return "\n".join(line.rstrip() for line in self.screen.display)

    def ntext(self):
        return norm(self.text())

    def settle(self, quiet=1.2, max_wait=15):
        """Read until the server has been quiet for `quiet` seconds."""
        start = last = time.time()
        while time.time() - start < max_wait:
            if self._pump(0.2):
                last = time.time()
            elif time.time() - last >= quiet:
                break

    def wait_for(self, *patterns, timeout=20):
        """Wait until any pattern (regex, accent-insensitive) is on screen. Returns it or None."""
        end = time.time() + timeout
        while True:
            screen = self.ntext()
            for p in patterns:
                if re.search(p, screen):
                    self.settle(quiet=0.4, max_wait=3)
                    return p
            if time.time() > end:
                return None
            self._pump(0.25)

    def on_info_screen(self):
        """The personal-info screen, where pressing Enter is forbidden."""
        return re.search(r"NO\s+OPRIMIR\s+TECLA", self.ntext()) is not None

    def send(self, keys, note="", secret=False):
        if ("\r" in keys or "\n" in keys) and self.on_info_screen():
            raise EnrollError(t("no_enter_guard"))
        if self.verbose:
            shown = "*" * len(keys) if secret else self.mask(keys)
            print(f"    > send {shown!r} {note}")
        self.chan.sendall(keys)
        time.sleep(0.15)

    def mask(self, text):
        """Hide personal info, even when RUMAD formats it, ex. (802)99-9999."""
        for s in self.secrets:
            pattern = r"[\s()\-/.]*".join(map(re.escape, s))
            text = re.sub(pattern, lambda m: "*" * len(m.group(0)), text)
        return text

    def dump(self, title):
        """Write the current screen to the log file (personal info masked)."""
        if not self.log:
            return
        screen = self.mask(self.text())
        stamp = dt.datetime.now().strftime("%H:%M:%S")
        self.log.write(f"\n===== {stamp} {title} =====\n{screen}\n")
        self.log.flush()

    def fail(self, msg):
        self.dump(f"ERROR: {msg}")
        raise EnrollError(msg)

    def press_key(self, key, expect, timeout=30):
        """Press a menu key and wait for the next screen. RUMAD menus never need Enter."""
        self.send(key)
        return self.wait_for(*expect, timeout=timeout) is not None

    # ---- the enrollment flow ----------------------------------------------
    def wait_main_menu(self):
        print(t("wait_menu"))
        # Wait for the prompt, which is drawn after the menu: typing earlier is risky.
        if not self.wait_for(r"OPCION DESEADA", timeout=30):
            self.fail(t("no_menu"))
        self.dump("main menu")

    def wait_info_screen(self, closed_pattern=None):
        """Wait for the personal-info form. Returns once it's on screen."""
        # Careful: the main menu itself says "Modificar Codigo de Acceso Permanente",
        # so "ACCESO PERMANENTE" only counts once the main menu is gone. Typing
        # personal info into a menu would pick random menu options.
        end = time.time() + 30
        while True:
            screen = self.ntext()
            if closed_pattern and re.search(closed_pattern, screen):
                self.dump("option not available")
                raise EnrollError(t("not_available"))
            on_menu = re.search(r"MENU PRINCIPAL|MENU DESPLIEGUE", screen)
            if self.on_info_screen() or re.search(r"SEGURO SOCIAL|FECHA\s+(DE\s+)?NAC", screen) or (
                    not on_menu and re.search(r"ACCESO PERMANENTE", screen)):
                self.settle(quiet=0.4, max_wait=3)
                break
            if time.time() > end:
                self.fail(t("no_info_screen"))
            self._pump(0.25)
        self.dump("personal info screen")

    def enter_personal_info(self, creds):
        print(t("entering_info"))
        # The screen says "<< NO oprimir tecla <Enter> al entrar los datos >>":
        # the fields advance on their own, so we only ever type digits here.
        for field in CRED_FIELDS:
            for ch in creds[field]:
                self.send(ch, secret=True)
            time.sleep(0.4)
            self._pump(0.3)

    def login_to_matricula(self, creds, semester):
        print(t("opening"))
        # RUMAD menus react to the key alone. No Enter here: it would land on the
        # personal-info form, where Enter is forbidden.
        self.send("2")
        self.wait_info_screen(closed_pattern=r"NO\s+ESTA\s+DISPONIBLE")
        self.enter_personal_info(creds)

        if not self.wait_for(r"INDIQUE SEMESTRE", r"1\s*=\s*1ER SEM", timeout=45):
            self.fail(t("no_sem_menu"))
        self.dump("semester menu")

        self.semester = semester
        print(t("choosing_sem", n=semester, name=semesters()[semester]))
        if not self.press_key(semester, [r"A\s*=\s*ALTA", r"INDIQUE\s*:"]):
            self.fail(t("no_cmd_menu"))
        self.dump("command menu")

    def course_list(self):
        """Rows of the enrolled-course table, squashed, ex. '1.HUMA3112001D3S'."""
        rows = []
        for line in self.screen.display[:ROWS - 4]:
            m = re.match(r"\s*\d{1,2}\.\s+(\S.*)", line)
            if m:
                rows.append(squash(norm(m.group(1))))
        return rows

    def is_enrolled(self, code, section=None):
        for row in self.course_list():
            if row.startswith(code) and (section is None or row[len(code):].startswith(section)):
                return True
        return False

    def wait_enrolled(self, code, section, quiet=3.0, max_wait=30):
        """After sending a section: wait until it shows in the list or RUMAD goes quiet."""
        start = last = time.time()
        while time.time() - start < max_wait:
            if self._pump(0.2):
                last = time.time()
            elif self.is_enrolled(code, section) or time.time() - last >= quiet:
                break
        return self.is_enrolled(code, section)

    # Messages that clearly mean "this won't work" - no point repeating the same try.
    EXPECTED_REJECTION = re.compile(
        r"CERRAD|LLEN[AO]|CUPO|NO\s+EXISTE|INVALID|INCORRECT|CONFLICT|NO\s+GRADO|"
        r"YA\s+(ESTA\s+)?MATRICULAD|DUPLICAD|REQUISITO|RESTRING|EXCEDE|NO\s+CUMPLE|NO\s+PERMITID")

    def expected_rejection(self, msg):
        return self.EXPECTED_REJECTION.search(norm(msg)) is not None

    def prompt_area(self):
        """The bottom of the screen, where RUMAD shows the current prompt."""
        return norm("\n".join(self.screen.display[-6:]))

    def at_course_prompt(self):
        area = self.prompt_area()
        return "ABREVIATURA" in area and not re.search(r"SECCI.N SELECCIONADA", area)

    def at_section_prompt(self):
        return re.search(r"SECCI.N SELECCIONADA", self.prompt_area()) is not None

    def available_sections(self, code):
        """Sections RUMAD lists under "SECCIONES DISPONIBLES CURSO: ININ 4010", or None."""
        lines = [norm(l) for l in self.screen.display]
        for i, line in enumerate(lines):
            m = re.search(r"SECCIONES\s+DISPONIBLES\s+CURSO:\s*([A-Z]{4})\s*(\d{4})", line)
            if not m:
                continue
            if m.group(1) + m.group(2) != code:
                return None  # a list for some other course
            col = line.index("SECCIONES")
            found = []
            for nxt in lines[i + 1:]:
                secs = re.findall(r"\b\d{3}[A-Z]?\b", nxt[col:])
                if not secs:
                    break
                found += secs
            return found
        return None

    def to_course_prompt(self, semester):
        """Get back to "Abreviatura y numero de curso", from wherever Alta left us.

        Never types a course code anywhere else: on the semester menu, the S in a
        code like FISI3172 means "salir" and logs you out.
        """
        for _ in range(4):
            if self.at_course_prompt():
                return
            screen = self.ntext()
            if self.at_section_prompt():
                self.send("CAN\r", "(back)")  # CAN can go all the way back to the semester menu
                self.wait_for(r"ABREVIATURA", r"INDIQUE SEMESTRE", r"A\s*=\s*ALTA", timeout=15)
            elif re.search(r"INDIQUE SEMESTRE", screen):
                self.press_key(self.semester, [r"A\s*=\s*ALTA", r"INDIQUE\s*:"])
            elif re.search(r"A\s*=\s*ALTA", screen):
                self.press_key("A", [r"ABREVIATURA"])
            else:
                self.wait_for(r"ABREVIATURA", r"INDIQUE SEMESTRE", r"A\s*=\s*ALTA", timeout=10)
        self.fail(t("lost_alta"))

    def enroll_course(self, code, sections):
        """Alta for one course. Returns ("ENROLLED", section) or ("FAILED", message).

        Sections are tried in order and each one only once (plus one retry on an
        unclear error), even if RUMAD sends us back to the course prompt in between.
        """
        msg = ""
        queue = list(sections)
        retried = set()
        course_tries = 0
        while queue:
            self.to_course_prompt(self.semester)
            print(t("trying_course", code=code), end=" ", flush=True)
            self.send(code + "\r")
            if not self.wait_for(r"SECCI.N SELECCIONADA", timeout=20):
                msg = self.bottom_message()
                print(t("not_accepted", msg=msg))
                self.dump(f"{code} not accepted")
                course_tries += 1
                if course_tries >= 2 or self.expected_rejection(msg):
                    return "FAILED", msg
                print(t("retry_same_course", code=code))
                time.sleep(3)
                continue
            print()

            available = self.available_sections(code)
            while queue and self.at_section_prompt():
                sec = queue.pop(0)
                if available is not None and sec not in available:
                    print(t("sec_unavailable", code=code, sec=sec))
                    msg = t("open_list", secs=" ".join(available))
                    continue
                print(t("trying", code=code, sec=sec), end=" ", flush=True)
                self.send(sec + "\r")
                if self.wait_enrolled(code, sec):
                    print(t("enrolled_now"))
                    self.dump(f"{code} {sec} enrolled")
                    return "ENROLLED", sec
                self.dump(f"{code} {sec} failed")
                listed = self.available_sections(code)
                if listed is not None:
                    available = listed  # RUMAD answers a bad section with the open ones
                if available is not None and sec not in available:
                    msg = t("open_list", secs=" ".join(available))
                    print(t("no_arrow", msg=msg))
                    continue
                msg = self.bottom_message()
                print(t("no_arrow", msg=msg))
                if sec not in retried and not self.expected_rejection(msg):
                    retried.add(sec)
                    print(t("retry_same", sec=sec))
                    time.sleep(3)
                    queue.insert(0, sec)
            # Left the section prompt: loop back, re-enter the course, go on with the next section.
        return "FAILED", msg

    def bottom_message(self):
        """The last few non-empty lines - where RUMAD shows messages and prompts."""
        lines = [l.strip() for l in self.screen.display[4:]
                 if l.strip() and not re.fullmatch(r"\d{1,2}\.", l.strip())]
        return " | ".join(lines[-3:])

    def alta(self, courses):
        print(t("starting_alta"))
        if not self.press_key("A", [r"ABREVIATURA"]):
            self.fail(t("no_alta"))
        self.dump("alta prompt")

        results = {}
        for code, sections in courses:
            if self.is_enrolled(code):
                print(t("already", code=code))
                results[code] = ("ALREADY", None)
                continue
            results[code] = self.enroll_course(code, sections)

        # Last look at the list, in case something marked FAILED did go through.
        for code, sections in courses:
            if results.get(code, ("",))[0] == "FAILED":
                late = next((s for s in sections if self.is_enrolled(code, s)), None)
                if late:
                    results[code] = ("ENROLLED", late)

        try:
            if self.at_section_prompt():
                self.send("CAN\r", "(back)")
                self.wait_for(r"ABREVIATURA", r"INDIQUE SEMESTRE", timeout=15)
            if self.at_course_prompt():
                self.send("FIN\r", "(finish Alta)")
                self.wait_for(r"A\s*=\s*ALTA", r"INDIQUE\s*:", timeout=10)
            self.dump("after FIN")
        except CONNECTION_ERRORS as e:
            print(t("problem", e=e))  # still report what was enrolled
        return results

    # ---- curriculum (Ver otra informacion -> Curriculo) ---------------------
    YEAR_RE = re.compile(r"^\s*([A-Z]+)\s+A.O\s*$")
    HALF_RE = re.compile(r"^\s*(?P<mark>[\^@?+%!/&])?\s*(?P<code>[A-Z]{4})\s+(?P<num>[0-9*]{4})"
                         r"\s+(?P<crs>\d+)\b(?P<rest>.*)$")

    def parse_curriculum_page(self):
        """[(year, column 0/1, course dict), ...] from the current HOJA DE EVALUACION screen."""
        year, rows = "", []
        for line in self.screen.display:
            n = norm(line)
            m = self.YEAR_RE.match(n)
            if m:
                year = " ".join(n.split())
                continue
            if "||" not in n:
                continue
            for col, half in enumerate(n.split("||", 1)):
                m = self.HALF_RE.match(half)
                if not m:
                    continue
                rest = m.group("rest").strip()
                course = {"mark": m.group("mark") or " ", "code": f"{m.group('code')} {m.group('num')}",
                          "crs": m.group("crs"), "sec": "", "grade": "", "session": ""}
                if "APROB" in rest:
                    course["grade"] = rest  # ex. APROB.- NIV.AV. (passed by advanced placement)
                else:
                    tok = rest.split()
                    if tok and not tok[0].startswith("-"):
                        course["sec"] = tok[0]
                        course["grade"] = tok[1] if len(tok) > 1 else ""
                        course["session"] = " ".join(tok[3:5])
                rows.append((year, col, course))
        return rows

    def curriculum(self, creds):
        """Main menu -> 5 Ver otra informacion -> 2 Curriculo -> info -> every page."""
        print(t("opening_info"))
        self.send("5")
        if not self.wait_for(r"MENU DESPLIEGUE", timeout=15):
            self.fail(t("no_info_menu"))
        self.dump("ver otra informacion menu")
        print(t("opening_curr"))
        self.send("2")
        self.wait_info_screen()
        self.enter_personal_info(creds)

        # "Cotejo de curriculo en proceso..." can take a long time: just wait.
        print(t("curr_wait"))
        start = time.time()
        next_note = start + 15
        while not re.search(r"INDIQUE PANTALLA", self.ntext()):
            now = time.time()
            if now - start > 300:
                self.fail(t("curr_timeout"))
            if self.on_info_screen() and now - start > 30:
                self.fail(t("info_rejected"))
            if now >= next_note:
                print(t("still_waiting", s=int(now - start)))
                next_note += 15
            self._pump(0.5)
        self.settle(quiet=1.0, max_wait=10)

        pages, seen = [], set()
        for _ in range(20):
            rows = self.parse_curriculum_page()
            sig = tuple((y, c, r["code"]) for y, c, r in rows)
            if sig in seen:
                break  # pressing P on the last page leaves us on the same page
            seen.add(sig)
            pages.append(rows)
            self.dump(f"curriculum page {len(pages)}")
            print(t("page_read", n=len(pages)))
            self.send("P")
            # Wait for the next page to replace this one.
            end = time.time() + 10
            while time.time() < end:
                self._pump(0.3)
                new = tuple((y, c, r["code"]) for y, c, r in self.parse_curriculum_page())
                if new != sig and re.search(r"INDIQUE PANTALLA", self.ntext()):
                    self.settle(quiet=0.8, max_wait=5)
                    break
            else:
                break  # nothing changed: that was the last page
        return [row for page in pages for row in page]

    def exit_curriculum(self):
        """F (Finalizar) -> 0 (Finalizar menu) -> 0 (Salir del sistema)."""
        try:
            self.send("F")
            if self.wait_for(r"MENU DESPLIEGUE", timeout=10):
                self.send("0")
                if self.wait_for(r"MENU PRINCIPAL", timeout=10):
                    self.send("0")
                    self.settle(quiet=1, max_wait=4)
        except CONNECTION_ERRORS:
            pass  # server already closed - that's fine

    def logout(self):
        """Exit the RUMAD way, one menu at a time, never by just dropping the line:
        command menu (Indique: A=Alta ... S=Salir) -> S, semester menu -> S,
        main menu -> 0 (Salir del sistema). Returns True if RUMAD logged us out."""
        if self.on_info_screen():
            return False  # typing there would go into the form; just disconnect
        menus = (r"S\s*=\s*SALIR", r"INDIQUE SEMESTRE", r"OPCION DESEADA")
        try:
            for _ in range(5):
                if not self.wait_for(*menus, timeout=20):
                    break  # unknown screen: don't type into it
                screen = self.ntext()
                self.dump("logout step")
                self.send("0" if re.search(r"OPCION DESEADA", screen) and
                          not re.search(r"INDIQUE", screen) else "S", "(exit)")
                self.settle(quiet=1.5, max_wait=10)
        except CONNECTION_ERRORS:
            pass  # RUMAD ended the session: that's the clean exit
        closed = self.chan.closed or self.chan.exit_status_ready() or "LOGGED OUT" in self.ntext()
        self.dump("after logout")
        print(t("logged_out") if closed else t("forced_out"))
        return closed


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def parse_start_at(value):
    """'2026-11-30 07:00', Puerto Rico time -> timezone-aware datetime."""
    try:
        when = dt.datetime.strptime(value.strip(), "%Y-%m-%d %H:%M")
    except ValueError:
        raise SystemExit(t("bad_start_at", value=value))
    return when.replace(tzinfo=PR_TZ)


def describe_time(target):
    """The start time in Puerto Rico and on this computer's clock."""
    return t("start_time", pr=f"{target.astimezone(PR_TZ):%Y-%m-%d %H:%M}",
             local=f"{target.astimezone():%Y-%m-%d %H:%M %Z}")


def wait_until(target):
    print(t("waiting_until", when=describe_time(target)))
    while True:
        left = (target - dt.datetime.now(dt.timezone.utc)).total_seconds()
        if left <= 0:
            return
        print(f"\r  {int(left // 3600):02d}:{int(left % 3600 // 60):02d}:{int(left % 60):02d} {t('left')}   ",
              end="", flush=True)
        time.sleep(min(left, 1))


def confirm_checkpoint(semester, courses, start=None):
    """Nothing sent yet: show the plan and ask before enrolling.

    Without a start time this runs right after logging in. With one it runs
    before the wait, so nobody has to be at the computer when it starts.
    """
    print(t("checkpoint"))
    print(t("not_connected") if start else t("logged_in", host=HOST))
    print(t("will_try", n=semester, name=semesters()[semester]))
    for code, secs in courses:
        backups = t("backups", secs=", ".join(secs[1:])) if len(secs) > 1 else ""
        print(t("plan_line", code=code, sec=secs[0], backups=backups))
    if start:
        print(t("starts_at", when=describe_time(start)))
        if start <= dt.datetime.now(dt.timezone.utc):
            print(t("start_passed"))
    while True:
        try:
            answer = input(t("proceed"))
        except EOFError:
            answer = "n"
        if is_yes(answer):
            print()
            return True
        if is_no(answer):
            return False
        print(t("yes_or_no"))


MARKS = ("^", "@", "?", "+", "%", "/", "!", "&")


def print_curriculum(rows):
    print(t("curr_title"))
    if not rows:
        print(t("curr_empty"))
        return
    # Keep RUMAD's order, but list each year's 1st-semester column before the 2nd.
    years = []
    for year, _, _ in rows:
        if year not in years:
            years.append(year)
    for year in years:
        print(f"\n  {year or '?'}")
        for col in (0, 1):
            courses = [c for y, cc, c in rows if y == year and cc == col]
            if not courses:
                continue
            print(t("curr_sem1" if col == 0 else "curr_sem2"))
            for c in courses:
                if c["sec"]:
                    info = t("curr_taken", sec=c["sec"], grade=c["grade"] or "-", session=c["session"])
                elif c["grade"]:
                    info = c["grade"]
                else:
                    info = t("curr_pending")
                print(f"     {c['mark']} {c['code']:<9}  {c['crs']} cr   {info}")
    used = sorted({c["mark"] for _, _, c in rows if c["mark"].strip()}, key=MARKS.index)
    if used:
        print(t("curr_legend"))
        for mk in used:
            print(f"     {mk} = {t('mark_' + mk)}")


def run_curriculum(creds, args):
    bot = Rumad([creds[f] for f in CRED_FIELDS], log_path=args.log, verbose=args.verbose)
    try:
        print(t("connecting", host=HOST))
        bot.connect()
        bot.wait_main_menu()
        rows = bot.curriculum(creds)
        bot.exit_curriculum()
        return rows
    finally:
        bot.close()


def run_once(creds, semester, courses, args):
    bot = Rumad([creds[f] for f in CRED_FIELDS], log_path=args.log, verbose=args.verbose)
    try:
        print(t("connecting", host=HOST))
        bot.connect()
        bot.wait_main_menu()
        if not args.yes:
            if not confirm_checkpoint(semester, courses):
                bot.logout()
                raise UserCancelled()
            args.yes = True  # only ask once, even if a retry reconnects
        bot.login_to_matricula(creds, semester)
        results = bot.alta(courses)
        bot.logout()
        return results
    finally:
        bot.close()


def build_parser():
    ap = argparse.ArgumentParser(description="Auto-enroll in UPRM courses through RUMAD.")
    ap.add_argument("-s", "--semester", choices=SEMESTERS, help="1=Aug-Dec, 2=Jan-May, 3=summer 1, 4=summer 2")
    ap.add_argument("-c", "--course", action="append", default=[],
                    help="COURSE:SECTION[,BACKUP,...]  ex. HUMA3112:001D,002D  (repeat for each course)")
    ap.add_argument("-f", "--file", help="text file with one course per line (see courses.example.txt)")
    ap.add_argument("--creds", default=DEFAULT_CREDS, help="path to credentials file")
    ap.add_argument("--setup", action="store_true", help="enter and save your login info, then exit")
    ap.add_argument("--start-at", metavar='"YYYY-MM-DD HH:MM"',
                    help="wait until this Puerto Rico time (AST, 24-hour) before starting")
    ap.add_argument("--retries", type=int, default=0,
                    help="if the connection/login fails, retry this many times (useful right when enrollment opens)")
    ap.add_argument("--retry-delay", type=int, default=20, help="seconds between retries (default 20)")
    ap.add_argument("--log", default=os.path.join(HERE, "rumad_log.txt"),
                    help="file to save screen snapshots (personal info is masked)")
    ap.add_argument("-y", "--yes", action="store_true",
                    help="skip the 'Proceed with enrollment? (y/n)' checkpoint")
    ap.add_argument("--curriculum", "--curriculo", action="store_true",
                    help="log in, show your curriculum (Ver otra informacion -> Curriculo) and exit. Enrolls nothing")
    ap.add_argument("--lang", choices=["en", "es"],
                    help="language for this run: en=English, es=Spanish (default: the one chosen in --setup)")
    ap.add_argument("-v", "--verbose", action="store_true", help="print every key sent and save SSH details to rumad_ssh_debug.log")
    return ap


def run(args):
    if args.verbose:
        paramiko.util.log_to_file(os.path.join(HERE, "rumad_ssh_debug.log"))

    global LANG
    if args.setup:
        LANG = args.lang or ask_language()
        save_credentials(prompt_credentials(), args.creds)
        return

    LANG = args.lang or saved_language(args.creds) or ask_language()
    if not args.lang and os.path.exists(args.creds) and saved_language(args.creds) is None:
        # Saved by an older version: remember the language from now on.
        try:
            with open(args.creds) as f:
                old = json.load(f)
            old["language"] = LANG
            save_credentials(old, args.creds, quiet=True)
            print(t("lang_saved", path=args.creds))
        except (OSError, ValueError):
            pass

    if args.curriculum:
        creds = load_credentials(args.creds)
        try:
            rows = run_curriculum(creds, args)
        except CONNECTION_ERRORS as e:
            print(t("problem", e=e))
            print(t("curr_failed", log=args.log))
            sys.exit(1)
        print_curriculum(rows)
        print(t("snapshots", log=args.log))
        return

    # Check the start time before asking anything else.
    start = parse_start_at(args.start_at) if args.start_at else None

    # Courses: from flags, file, or ask.
    courses = [parse_course(c) for c in args.course]
    if args.file:
        courses += read_courses_file(args.file)
    if not courses:
        print(t("enter_courses"))
        print(t("course_ex"))
        while True:
            line = input(t("course_prompt")).strip()
            if not line:
                break
            courses.append(parse_course(line))
    courses = [c for c in courses if c]
    if not courses:
        raise SystemExit(t("no_courses"))

    semester = args.semester
    while semester not in SEMESTERS:
        for k, v in semesters().items():
            print(f"  {k} = {v}")
        semester = input(t("sem_prompt")).strip()

    creds = load_credentials(args.creds)

    print(t("plan"))
    print(t("plan_sem", n=semester, name=semesters()[semester]))
    for code, secs in courses:
        print(t("plan_course", code=code, secs=", ".join(secs)))

    if start:
        # Confirm now: at the start time there may be nobody at the keyboard.
        if not args.yes:
            if not confirm_checkpoint(semester, courses, start):
                print(t("cancelled_cp"))
                return
            args.yes = True
        wait_until(start)
        print()

    attempt = 0
    while True:
        try:
            results = run_once(creds, semester, courses, args)
            break
        except UserCancelled:
            print(t("cancelled_cp"))
            return
        except TooEarly as e:
            if e.when:
                print("\n" + t("too_early", when=f"{e.when:%Y-%m-%d %I:%M %p}",
                                local=f"{e.when.astimezone():%I:%M %p %Z}"))
                hint = "too_early_menu" if getattr(args, "menu", False) else "too_early_cli"
                print(t(hint, arg=f"{e.when:%Y-%m-%d %H:%M}"))
            else:
                print(t("problem", e=t("conn_closed", screen="")))
            print(t("snapshots", log=args.log))
            sys.exit(1)
        except CONNECTION_ERRORS as e:
            attempt += 1
            print(t("problem", e=e))
            if attempt > args.retries:
                print(t("giving_up", log=args.log))
                sys.exit(1)
            print(t("retrying", s=args.retry_delay, a=attempt, r=args.retries))
            time.sleep(args.retry_delay)

    print_result(courses, results)
    print(t("snapshots", log=args.log))
    print(t("double_check"))


# --------------------------------------------------------------------------- #
# Look: start-up banner and the result "monitor"
# --------------------------------------------------------------------------- #
def use_color():
    if os.environ.get("NO_COLOR") or not sys.stdout.isatty():
        return False
    if sys.platform == "win32":
        os.system("")  # turns on color codes in the Windows console
    return True


COLOR = use_color()


def paint(text, code):
    """`text` in an ANSI color/style, or plain when colors are off."""
    return f"\033[{code}m{text}\033[0m" if COLOR else text


GREENS = ("38;5;40", "38;5;40", "38;5;34", "38;5;34", "38;5;28", "38;5;22")  # bright -> dark
GREEN, RED, DIM, BOLD = "38;5;34", "38;5;160", "2", "1"

BLOCK_LETTERS = {
    "R": ["██████╗ ", "██╔══██╗", "██████╔╝", "██╔══██╗", "██║  ██║", "╚═╝  ╚═╝"],
    "U": ["██╗   ██╗", "██║   ██║", "██║   ██║", "██║   ██║", "╚██████╔╝", " ╚═════╝ "],
    "M": ["███╗   ███╗", "████╗ ████║", "██╔████╔██║", "██║╚██╔╝██║", "██║ ╚═╝ ██║", "╚═╝     ╚═╝"],
    "A": [" █████╗ ", "██╔══██╗", "███████║", "██╔══██║", "██║  ██║", "╚═╝  ╚═╝"],
    "D": ["██████╗ ", "██╔══██╗", "██║  ██║", "██║  ██║", "██████╔╝", "╚═════╝ "],
}


def show_banner():
    """Shown once at start-up."""
    try:
        print()
        for i in range(6):
            print("  " + paint("".join(BLOCK_LETTERS[c][i] for c in "RUMAD"), GREENS[i]))
        print("      " + paint("A U T O - E N R O L L", BOLD) + "   " + paint("·  UPR Mayagüez", DIM))
        print()
    except UnicodeEncodeError:  # a console that can't show the block characters
        print("\n  RUMAD Auto-Enroll - UPR Mayaguez")


RESULT_MARKS = {"ENROLLED": ("✓", GREEN), "ALREADY": ("=", GREEN), "FAILED": ("✗", RED), "NOT TRIED": ("-", DIM)}


def print_result(courses, results):
    """The result as a little retro monitor, then details for anything that failed."""
    rows = []
    for code, _ in courses:
        status, detail = results.get(code, ("NOT TRIED", None))
        sec = detail if status == "ENROLLED" else ""
        rows.append((code, sec, status))
    inner = max(18, max(len(f" {c} {s:<5}  ✓ ") for c, s, _ in rows))
    counts = {}
    for _, _, status in rows:
        counts[status] = counts.get(status, 0) + 1
    side = [paint(t("r_title"), BOLD), paint("─" * len(t("r_title")), GREEN)]
    for status in ("ENROLLED", "ALREADY", "FAILED", "NOT TRIED"):
        if counts.get(status):
            mark, color = RESULT_MARKS[status]
            side.append(paint(mark, color) + " " + t("r_" + status, n=counts[status]))

    def line(styled, plain):
        return paint("│", GREEN) + styled + " " * (inner - len(plain)) + paint("│", GREEN)

    screen = [paint("┌" + "─" * inner + "┐", GREEN),
              line(" " + paint(">", DIM) + " FIN" + paint("_", GREEN), " > FIN_")]
    for code, sec, status in rows:
        mark, color = RESULT_MARKS[status]
        text = f" {code} {sec:<5}  "
        screen.append(line(text + paint(mark, color), text + mark))
    half = inner // 2
    screen.append(paint("└" + "─" * half + "┬" + "─" * (inner - half - 1) + "┘", GREEN))
    screen.append(paint(" " * (half - 1) + "──┴──", GREEN))

    try:
        print()
        for i, left in enumerate(screen):
            right = side[i] if i < len(side) else ""
            print("  " + left + ("   " + right if right else ""))
    except UnicodeEncodeError:
        pass
    # Details: section numbers and RUMAD's messages for what didn't work.
    print()
    for code, _ in courses:
        status, detail = results.get(code, ("NOT TRIED", None))
        extra = t("section_word", sec=detail) if status == "ENROLLED" else (f"  ({detail})" if detail else "")
        print(f"  {code}: {t('st_' + status)}{extra}")


# --------------------------------------------------------------------------- #
# Menu: used when the program is started with no options, e.g. by
# double-clicking the downloaded app. Asks for everything the options do.
# --------------------------------------------------------------------------- #
def ask_start_at():
    """A Puerto Rico start time, or None to start right away."""
    print(t("m_start_q"))
    while True:
        value = input(t("m_start_prompt")).strip()
        if not value:
            return None
        try:
            parse_start_at(value)
            return value
        except SystemExit as e:
            print(f"  {e}")


def ask_number(prompt, default):
    while True:
        value = input(prompt).strip()
        if not value:
            return default
        if value.isdigit():
            return int(value)
        print(t("only_digits"))


def ask_courses(args):
    """Fill args.file or args.course, offering courses.txt next to the app."""
    path = os.path.join(HERE, "courses.txt")
    if os.path.exists(path):
        try:
            found = read_courses_file(path)
        except SystemExit as e:  # a bad line in the file
            print(f"  {path}: {e}")
            found = []
        if found:
            print(t("m_found_file", path=path))
            for code, secs in found:
                print(t("plan_course", code=code, secs=", ".join(secs)))
            if not is_no(input(t("m_use_file"))):
                args.file = path
                return
    print("\n" + t("enter_courses"))
    print(t("course_ex"))
    while True:
        line = input(t("course_prompt")).strip()
        if not line:
            if args.course:
                break
            print(t("no_courses"))
            continue
        try:
            if parse_course(line):
                args.course.append(line)
        except SystemExit as e:  # bad code or no section: ask again
            print(f"  {e}")
    offer_save_courses(args.course, path)


def offer_save_courses(lines, path):
    """Offer to save typed courses to courses.txt so next time they're one Enter away."""
    q = "m_replace_file" if os.path.exists(path) else "m_save_file"
    if not is_yes(input(t(q, path=path))):
        return
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(t("m_file_header") + "\n")
            for line in lines:
                code, secs = parse_course(line)
                f.write(f"{code}:{','.join(secs)}\n")
        print(t("m_file_saved", path=path))
    except OSError as e:
        print(t("problem", e=e))


def ask_semester(args):
    print()
    while args.semester not in SEMESTERS:
        for k, v in semesters().items():
            print(f"  {k} = {v}")
        args.semester = input(t("sem_prompt")).strip()


def menu():
    global LANG
    LANG = saved_language(DEFAULT_CREDS) or ask_language()
    while True:
        print(t("m_title"))
        if not os.path.exists(DEFAULT_CREDS):
            print(t("m_first_time"))
        print(t("m_options"))
        try:
            choice = input("> ").strip().upper()
        except (KeyboardInterrupt, EOFError):
            print()
            return
        args = build_parser().parse_args([])
        args.menu = True
        if choice == "1":
            ask_courses(args)
            ask_semester(args)
            args.start_at = ask_start_at()
            if args.start_at:
                args.retries = ask_number(t("m_retries", n=30), 30)
                args.retry_delay = ask_number(t("m_delay", n=10), 10)
            else:
                args.retries = ask_number(t("m_retries", n=0), 0)
                if args.retries:
                    args.retry_delay = ask_number(t("m_delay", n=args.retry_delay), args.retry_delay)
        elif choice == "2":
            args.curriculum = True
        elif choice == "3":
            args.setup = True
        elif choice in ("0", "Q", "S"):
            return
        else:
            print(t("m_bad_choice"))
            continue
        try:
            run(args)
        except KeyboardInterrupt:
            print(t("cancelled"))
        except SystemExit as e:
            if isinstance(e.code, str):
                print(e.code)
        try:
            input(t("m_back"))
        except (KeyboardInterrupt, EOFError):
            print()
            return


def main():
    if not any(a in ("-h", "--help") for a in sys.argv[1:]):
        show_banner()
    if not any(a == "--creds" or a.startswith("--creds=") for a in sys.argv[1:]):
        move_old_credentials()
    if len(sys.argv) == 1:
        menu()
    else:
        run(build_parser().parse_args())


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(t("cancelled"))
