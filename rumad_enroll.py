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
    python rumad_enroll.py -s 1 -f courses.txt --start-at "2026-11-20 06:59"
"""

import argparse
import datetime as dt
import getpass
import json
import os
import re
import socket
import stat
import sys
import time
import unicodedata

try:
    import paramiko
    import pyte
except ImportError as e:
    print(f"Missing library: {e}")
    print(f"This script is running with: {sys.executable}")
    print("Did you activate the virtual environment first?")
    print("  Mac:     source .venv/bin/activate")
    print("  Windows: .venv\\Scripts\\activate")
    print("Then: pip install -r requirements.txt   (see '1. One-time setup' in README.md)")
    sys.exit(1)

if int(paramiko.__version__.split(".")[0]) >= 4:
    print(f"paramiko {paramiko.__version__} is too new for RUMAD (it dropped the old SSH keys RUMAD uses).")
    print("Fix it with:  pip install -r requirements.txt")
    sys.exit(1)

HOST = "rumad.uprm.edu"
PORT = 22
LOGIN_USER = "estudiante"
COLS, ROWS = 80, 24
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CREDS = os.path.join(HERE, "credentials.json")

SEMESTERS = {
    "1": "First semester (Aug-Dec)",
    "2": "Second semester (Jan-May)",
    "3": "First summer / extended summer",
    "4": "Second summer / early admission",
}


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


class SSHLoginError(EnrollError):
    """The SSH login as 'estudiante' itself was rejected (wrong/missing password)."""


# --------------------------------------------------------------------------- #
# Credentials
# --------------------------------------------------------------------------- #
def ask_digits(label, length=None, secret=False):
    while True:
        value = (getpass.getpass if secret else input)(f"{label}: ").strip()
        value = re.sub(r"[\s/\-]", "", value)  # RUMAD wants no spaces/slashes/dashes
        if not value.isdigit():
            print("  Only digits please.")
            continue
        if length and len(value) != length:
            print(f"  Must be exactly {length} digits.")
            continue
        return value


def ask_ssh_password():
    print("The SSH login is user 'estudiante'. Type its password (the one PuTTY asks for),")
    print("or just press Enter if it has none.")
    return getpass.getpass("SSH password for 'estudiante' (hidden): ").strip()


def prompt_credentials():
    print("\nEnter your RUMAD login info (no spaces, slashes or dashes).")
    return {
        "ssh_password": ask_ssh_password(),
        "student_id": ask_digits("Student ID number (ex. 802999999)", 9),
        "access_code": ask_digits("Permanent access code (ex. 1234)", secret=True),
        "ssn_last4": ask_digits("Last 4 digits of SSN", 4, secret=True),
        "birth_date": ask_digits("Date of birth MMDDYYYY (ex. 01312005)", 8),
    }


def save_credentials(creds, path):
    with open(path, "w") as f:
        json.dump(creds, f, indent=2)
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)  # only you can read it
    except OSError:
        pass
    print(f"Saved login info to {path}")


def load_credentials(path):
    if not os.path.exists(path):
        print(f"No saved login info found at {path}.")
        creds = prompt_credentials()
        if input("Save this info for next semester? [y/N]: ").strip().lower() == "y":
            save_credentials(creds, path)
        return creds
    with open(path) as f:
        creds = json.load(f)
    missing = {"student_id", "access_code", "ssn_last4", "birth_date"} - set(creds)
    if missing:
        raise SystemExit(f"{path} is missing: {', '.join(sorted(missing))}. Run --setup again.")
    if "ssh_password" not in creds:  # saved by an older version of the script
        print(f"{path} has no SSH password yet.")
        creds["ssh_password"] = ask_ssh_password()
        save_credentials(creds, path)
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
        raise SystemExit(f"Bad course code '{code}'. Use 4 letters + 4 digits, ex. HUMA3112.")
    if not sections:
        raise SystemExit(f"No section given for {code}. Use ex. {code}:001D (backups: {code}:001D,002D)")
    return code, sections


def read_courses_file(path):
    courses = []
    with open(path) as f:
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
        self.log = open(log_path, "a", encoding="utf-8") if log_path else None
        self.verbose = verbose
        self.transport = None
        self.chan = None

    # ---- connection -------------------------------------------------------
    def connect(self, password=""):
        sock = socket.create_connection((HOST, PORT), timeout=20)
        t = paramiko.Transport(sock)
        t.start_client(timeout=20)
        # Try every way a server might accept the password (or a blank one),
        # and remember why each one failed so the error message is useful.
        notes = []

        def answers(title, instructions, prompts):
            notes.append(f"keyboard-interactive prompts: {[p[0] for p in prompts]}")
            return [password] * len(prompts)

        for name, attempt in (
            ("none", lambda: t.auth_none(LOGIN_USER)),
            ("password", lambda: t.auth_password(LOGIN_USER, password)),
            ("keyboard-interactive", lambda: t.auth_interactive(LOGIN_USER, answers)),
        ):
            if not t.is_active():
                notes.append(f"{name}: skipped, server closed the connection")
                break
            try:
                attempt()
            except paramiko.BadAuthenticationType as e:
                notes.append(f"{name}: not allowed (server allows {e.allowed_types})")
            except paramiko.SSHException as e:
                notes.append(f"{name}: {type(e).__name__}: {e}")
            if t.is_authenticated():
                break
        if not t.is_authenticated():
            details = "\n    ".join(notes)
            t.close()
            which = "the saved SSH password" if password else "a blank password"
            raise SSHLoginError(
                f"Could not log in as 'estudiante' with {which}.\n"
                f"    Server version: {t.remote_version}\n    {details}\n"
                "    Check the SSH password (run --setup again to change it). If it's right,\n"
                "    send this whole message to whoever maintains the script."
            )
        self.transport = t
        self.chan = t.open_session()
        self.chan.get_pty(term="xterm", width=COLS, height=ROWS)
        self.chan.invoke_shell()
        self.chan.settimeout(0.0)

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
                self.stream.feed(data.decode("utf-8", errors="replace"))
                got = True
            elif self.chan.exit_status_ready() or self.chan.closed:
                raise EnrollError("RUMAD closed the connection.")
            else:
                time.sleep(0.05)
        return got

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

    def send(self, keys, note=""):
        if self.verbose:
            shown = keys
            for s in self.secrets:
                shown = shown.replace(s, "*" * len(s))
            print(f"    > send {shown!r} {note}")
        self.chan.send(keys)
        time.sleep(0.15)

    def dump(self, title):
        """Write the current screen to the log file (personal info masked)."""
        if not self.log:
            return
        screen = self.text()
        for s in self.secrets:
            screen = screen.replace(s, "*" * len(s))
        stamp = dt.datetime.now().strftime("%H:%M:%S")
        self.log.write(f"\n===== {stamp} {title} =====\n{screen}\n")
        self.log.flush()

    def fail(self, msg):
        self.dump(f"ERROR: {msg}")
        raise EnrollError(msg)

    def key_then_maybe_enter(self, key, expect, timeout=4):
        """Press a menu key. If the next screen doesn't show up, press Enter too."""
        self.send(key)
        if self.wait_for(*expect, timeout=timeout):
            return True
        self.send("\r", "(Enter)")
        return self.wait_for(*expect, timeout=timeout + 6) is not None

    # ---- the enrollment flow ----------------------------------------------
    def login_to_matricula(self, creds, semester):
        print("  Waiting for main menu...")
        if not self.wait_for(r"OPCION DESEADA", r"MENU PRINCIPAL", timeout=30):
            self.fail("Main menu never appeared.")
        self.dump("main menu")

        print("  Opening 'Seleccion de Secciones (Matricula)'...")
        self.send("2")
        self.send("\r")
        if not self.wait_for(r"SEGURO SOCIAL", r"ACCESO PERMANENTE", r"FECHA NACIMIENTO", timeout=20):
            self.fail("Personal-info screen never appeared (enrollment may be closed).")
        self.dump("personal info screen")

        print("  Entering personal info...")
        # The guide says: do NOT press Enter, the fields advance on their own.
        for field in ("student_id", "access_code", "ssn_last4", "birth_date"):
            for ch in creds[field]:
                self.send(ch)
            time.sleep(0.4)
            self._pump(0.3)

        hit = self.wait_for(r"INDIQUE SEMESTRE", r"1\s*=\s*1ER SEM", timeout=20)
        if not hit:
            # Some setups do want an Enter after the last field.
            self.send("\r", "(Enter)")
            hit = self.wait_for(r"INDIQUE SEMESTRE", r"1\s*=\s*1ER SEM", timeout=10)
        if not hit:
            self.fail("Semester menu never appeared - check your login info, or see the log.")
        self.dump("semester menu")

        print(f"  Choosing semester {semester} ({SEMESTERS[semester]})...")
        if not self.key_then_maybe_enter(semester, [r"A\s*=\s*ALTA", r"INDIQUE\s*:"]):
            self.fail("Command menu (A=Alta...) never appeared after choosing the semester.")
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

    def bottom_message(self):
        """The last few non-empty lines - where RUMAD shows messages and prompts."""
        lines = [l.strip() for l in self.screen.display
                 if l.strip() and not re.fullmatch(r"\d{1,2}\.", l.strip())]
        return " | ".join(lines[-3:])

    def alta(self, courses):
        print("  Starting 'Alta' (enroll)...")
        if not self.key_then_maybe_enter("A", [r"ABREVIATURA"]):
            self.fail("'Alta' prompt (Abreviatura y numero de curso) never appeared.")
        self.dump("alta prompt")

        results = {}
        for code, sections in courses:
            if self.is_enrolled(code):
                print(f"  {code}: already in your list - skipping.")
                results[code] = ("ALREADY", None)
                continue

            done = False
            for sec in sections:
                print(f"  {code} section {sec}...", end=" ", flush=True)
                if not re.search(r"ABREVIATURA", self.ntext()):
                    self.wait_for(r"ABREVIATURA", timeout=10)
                self.send(code + "\r")
                if not self.wait_for(r"SECCION SELECCIONADA", timeout=10):
                    msg = self.bottom_message()
                    print(f"course not accepted -> {msg}")
                    self.dump(f"{code} not accepted")
                    results[code] = ("FAILED", msg)
                    break  # course itself is the problem; no point trying other sections

                self.send(sec + "\r")
                self.settle(quiet=1.5)
                if self.is_enrolled(code, sec):
                    print("ENROLLED")
                    self.dump(f"{code} {sec} enrolled")
                    results[code] = ("ENROLLED", sec)
                    done = True
                    break

                msg = self.bottom_message()
                print(f"no -> {msg}")
                self.dump(f"{code} {sec} failed")
                results[code] = ("FAILED", msg)
                # If RUMAD is still asking for a section, go back to the course prompt.
                if re.search(r"SECCION SELECCIONADA", self.ntext()):
                    self.send("CAN\r", "(back)")
                    self.wait_for(r"ABREVIATURA", timeout=10)
            if not done and code not in results:
                results[code] = ("FAILED", self.bottom_message())

        self.send("FIN\r", "(finish Alta)")
        self.wait_for(r"A\s*=\s*ALTA", r"INDIQUE\s*:", timeout=10)
        self.dump("after FIN")
        return results

    def logout(self):
        """Back out politely, like the guide asks (S = salir, 0 = salir del sistema)."""
        try:
            self.key_then_maybe_enter("S", [r"INDIQUE SEMESTRE", r"OPCION DESEADA"], timeout=4)
            if re.search(r"INDIQUE SEMESTRE", self.ntext()):
                self.key_then_maybe_enter("S", [r"OPCION DESEADA"], timeout=4)
            if re.search(r"OPCION DESEADA", self.ntext()):
                self.send("0\r")
                self.settle(quiet=1, max_wait=4)
        except EnrollError:
            pass  # server already closed - that's fine


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def wait_until(when):
    target = dt.datetime.strptime(when, "%Y-%m-%d %H:%M")
    print(f"Waiting until {target:%Y-%m-%d %H:%M} (Ctrl+C to cancel)...")
    while True:
        left = (target - dt.datetime.now()).total_seconds()
        if left <= 0:
            return
        print(f"\r  {int(left // 3600):02d}:{int(left % 3600 // 60):02d}:{int(left % 60):02d} left   ",
              end="", flush=True)
        time.sleep(min(left, 1))


def run_once(creds, semester, courses, args):
    bot = Rumad(list(creds.values()), log_path=args.log, verbose=args.verbose)
    try:
        print(f"Connecting to {HOST}...")
        bot.connect(creds.get("ssh_password", ""))
        bot.login_to_matricula(creds, semester)
        results = bot.alta(courses)
        bot.logout()
        return results
    finally:
        bot.close()


def main():
    ap = argparse.ArgumentParser(description="Auto-enroll in UPRM courses through RUMAD.")
    ap.add_argument("-s", "--semester", choices=list(SEMESTERS), help="1=Aug-Dec, 2=Jan-May, 3=summer 1, 4=summer 2")
    ap.add_argument("-c", "--course", action="append", default=[],
                    help="COURSE:SECTION[,BACKUP,...]  ex. HUMA3112:001D,002D  (repeat for each course)")
    ap.add_argument("-f", "--file", help="text file with one course per line (see courses.example.txt)")
    ap.add_argument("--creds", default=DEFAULT_CREDS, help="path to credentials file")
    ap.add_argument("--setup", action="store_true", help="enter and save your login info, then exit")
    ap.add_argument("--start-at", metavar='"YYYY-MM-DD HH:MM"', help="wait until this time before starting")
    ap.add_argument("--retries", type=int, default=0,
                    help="if the connection/login fails, retry this many times (useful right when enrollment opens)")
    ap.add_argument("--retry-delay", type=int, default=20, help="seconds between retries (default 20)")
    ap.add_argument("--log", default=os.path.join(HERE, "rumad_log.txt"),
                    help="file to save screen snapshots (personal info is masked)")
    ap.add_argument("-v", "--verbose", action="store_true", help="print every key sent and save SSH details to rumad_ssh_debug.log")
    args = ap.parse_args()
    if args.verbose:
        paramiko.util.log_to_file(os.path.join(HERE, "rumad_ssh_debug.log"))

    if args.setup:
        save_credentials(prompt_credentials(), args.creds)
        return

    # Courses: from flags, file, or ask.
    courses = [parse_course(c) for c in args.course]
    if args.file:
        courses += read_courses_file(args.file)
    if not courses:
        print("Enter courses one per line as COURSE:SECTION (backups after commas), blank line to finish.")
        print("  ex. HUMA3112:001D,002D")
        while True:
            line = input("  course> ").strip()
            if not line:
                break
            courses.append(parse_course(line))
    courses = [c for c in courses if c]
    if not courses:
        raise SystemExit("No courses given.")

    semester = args.semester
    while semester not in SEMESTERS:
        for k, v in SEMESTERS.items():
            print(f"  {k} = {v}")
        semester = input("Semester number: ").strip()

    creds = load_credentials(args.creds)

    print("\nPlan:")
    print(f"  Semester {semester}: {SEMESTERS[semester]}")
    for code, secs in courses:
        print(f"  {code}  sections: {', '.join(secs)}")

    if args.start_at:
        wait_until(args.start_at)
        print()

    attempt = 0
    while True:
        try:
            results = run_once(creds, semester, courses, args)
            break
        except SSHLoginError as e:
            # Retrying with the same password won't help: ask for it instead.
            print(f"\n  Problem: {e}")
            if not sys.stdin.isatty():
                print(f"Giving up. Screen snapshots are in {args.log}")
                sys.exit(1)
            print("\nLet's try a different SSH password.")
            creds["ssh_password"] = ask_ssh_password()
            if os.path.exists(args.creds):
                save_credentials(creds, args.creds)
        except (EnrollError, paramiko.SSHException, OSError) as e:
            attempt += 1
            print(f"\n  Problem: {e}")
            if attempt > args.retries:
                print(f"Giving up. Screen snapshots are in {args.log}")
                sys.exit(1)
            print(f"  Retrying in {args.retry_delay}s ({attempt}/{args.retries})...")
            time.sleep(args.retry_delay)

    print("\n===== RESULT =====")
    for code, _ in courses:
        status, detail = results.get(code, ("NOT TRIED", None))
        extra = f" section {detail}" if status == "ENROLLED" else (f"  ({detail})" if detail else "")
        print(f"  {code}: {status}{extra}")
    print(f"\nScreen snapshots saved to {args.log}")
    print("Always double-check your schedule in RUMAD / the student portal.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nCancelled.")
