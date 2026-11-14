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
    print(f"Missing library / Falta una librería: {e}")
    print(f"Python: {sys.executable}")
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
COLS, ROWS = 80, 24
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CREDS = os.path.join(HERE, "credentials.json")

CRED_FIELDS = ("student_id", "access_code", "ssn_last4", "birth_date")

# --------------------------------------------------------------------------- #
# Language: every message the user sees, in English and Spanish.
# --------------------------------------------------------------------------- #
LANG = "en"  # set in main() from --lang, credentials.json, or by asking

MSG = {
    # semesters
    "sem1": ("First semester (Aug-Dec)", "Primer semestre (ago-dic)"),
    "sem2": ("Second semester (Jan-May)", "Segundo semestre (ene-may)"),
    "sem3": ("First summer / extended summer", "Primer verano / verano extendido"),
    "sem4": ("Second summer / early admission", "Segundo verano / admisión temprana"),
    # credentials
    "only_digits": ("  Only digits please.", "  Solo números, por favor."),
    "exact_digits": ("  Must be exactly {n} digits.", "  Deben ser exactamente {n} dígitos."),
    "enter_info": ("\nEnter your RUMAD login info (no spaces, slashes or dashes).",
                   "\nEntra tu información de RUMAD (sin espacios, barras ni guiones)."),
    "ask_id": ("Student ID number (ex. 802999999)", "Número de estudiante (ej. 802999999)"),
    "ask_code": ("Permanent access code (ex. 1234)", "Código de acceso permanente (ej. 1234)"),
    "ask_ssn": ("Last 4 digits of SSN", "Últimos 4 dígitos del seguro social"),
    "ask_dob": ("Date of birth MMDDYYYY (ex. 01312005)", "Fecha de nacimiento MMDDAAAA (ej. 01312005)"),
    "saved": ("Saved login info to {path}", "Información guardada en {path}"),
    "no_saved": ("No saved login info found at {path}.", "No hay información guardada en {path}."),
    "save_q": ("Save this info for next semester? [y/N]: ", "¿Guardar esta información para el próximo semestre? [s/N]: "),
    "creds_missing": ("{path} is missing: {fields}. Run --setup again.",
                      "A {path} le falta: {fields}. Corre --setup otra vez."),
    "lang_saved": ("Language saved to {path}", "Idioma guardado en {path}"),
    # courses
    "bad_code": ("Bad course code '{code}'. Use 4 letters + 4 digits, ex. HUMA3112.",
                 "Código de curso inválido '{code}'. Usa 4 letras + 4 números, ej. HUMA3112."),
    "no_section": ("No section given for {code}. Use ex. {code}:001D (backups: {code}:001D,002D)",
                   "No diste sección para {code}. Usa ej. {code}:001D (alternas: {code}:001D,002D)"),
    "enter_courses": ("Enter courses one per line as COURSE:SECTION (backups after commas), blank line to finish.",
                      "Entra un curso por línea como CURSO:SECCIÓN (alternas después de comas), línea en blanco para terminar."),
    "course_ex": ("  ex. HUMA3112:001D,002D", "  ej. HUMA3112:001D,002D"),
    "course_prompt": ("  course> ", "  curso> "),
    "no_courses": ("No courses given.", "No diste ningún curso."),
    "sem_prompt": ("Semester number: ", "Número de semestre: "),
    # connection / RUMAD screens
    "login_failed": ("Could not log in as 'estudiante' with a blank password.\n"
                     "    Server version: {version}\n    {details}\n"
                     "    Please send this whole message to whoever maintains the script.",
                     "No se pudo entrar como 'estudiante' con contraseña en blanco.\n"
                     "    Versión del servidor: {version}\n    {details}\n"
                     "    Envía este mensaje completo a quien mantiene el programa."),
    "conn_closed": ("RUMAD closed the connection.", "RUMAD cerró la conexión."),
    "wait_menu": ("  Waiting for main menu...", "  Esperando el menú principal..."),
    "no_menu": ("Main menu never appeared.", "El menú principal nunca apareció."),
    "opening": ("  Opening 'Seleccion de Secciones (Matricula)'...", "  Abriendo 'Selección de Secciones (Matrícula)'..."),
    "not_available": ("RUMAD says Matricula is not available right now "
                      "('Opcion NO esta disponible por el momento'). Enrollment isn't open yet. Nothing was entered.",
                      "RUMAD dice que la Matrícula no está disponible ahora "
                      "('Opcion NO esta disponible por el momento'). La matrícula todavía no ha abierto. No se entró nada."),
    "no_info_screen": ("Personal-info screen never appeared (enrollment may be closed). Nothing was entered.",
                       "La pantalla de información personal nunca apareció (la matrícula puede estar cerrada). No se entró nada."),
    "no_enter_guard": ("Refused to press Enter on the personal-info screen (RUMAD says not to). Stopping.",
                       "No se oprimió Enter en la pantalla de información personal (RUMAD dice que no). Deteniendo."),
    "entering_info": ("  Entering personal info...", "  Entrando tu información personal..."),
    "no_sem_menu": ("Semester menu never appeared - check your login info, or see the log.",
                    "El menú de semestre nunca apareció - revisa tu información, o mira el log."),
    "choosing_sem": ("  Choosing semester {n} ({name})...", "  Escogiendo semestre {n} ({name})..."),
    "no_cmd_menu": ("Command menu (A=Alta...) never appeared after choosing the semester.",
                    "El menú de comandos (A=Alta...) nunca apareció después de escoger el semestre."),
    "starting_alta": ("  Starting 'Alta' (enroll)...", "  Comenzando 'Alta' (matricular)..."),
    "no_alta": ("'Alta' prompt (Abreviatura y numero de curso) never appeared.",
                "La pantalla de 'Alta' (Abreviatura y número de curso) nunca apareció."),
    "already": ("  {code}: already in your list - skipping.", "  {code}: ya está en tu lista - saltando."),
    "trying": ("  {code} section {sec}...", "  {code} sección {sec}..."),
    "not_accepted": ("course not accepted -> {msg}", "curso no aceptado -> {msg}"),
    "enrolled_now": ("ENROLLED", "MATRICULADO"),
    "no_arrow": ("no -> {msg}", "no -> {msg}"),
    # main flow
    "waiting_until": ("Waiting until {when} (Ctrl+C to cancel)...", "Esperando hasta {when} (Ctrl+C para cancelar)..."),
    "left": ("left", "restante"),
    "checkpoint": ("\n===== CHECKPOINT =====", "\n===== PUNTO DE CONTROL ====="),
    "logged_in": ("Logged in to {host} successfully. Nothing has been entered yet.",
                  "Entraste a {host} con éxito. Todavía no se ha entrado nada."),
    "will_try": ("It will now try to enroll you in semester {n} ({name}):",
                 "Ahora va a tratar de matricularte en el semestre {n} ({name}):"),
    "backups": ("  (backups: {secs})", "  (alternas: {secs})"),
    "plan_line": ("  {code}  section {sec}{backups}", "  {code}  sección {sec}{backups}"),
    "proceed": ("Proceed with enrollment? (y/n): ", "¿Continuar con la matrícula? (s/n): "),
    "yes_or_no": ("  Please type y or n.", "  Escribe s o n, por favor."),
    "connecting": ("Connecting to {host}...", "Conectando a {host}..."),
    "plan": ("\nPlan:", "\nPlan:"),
    "plan_sem": ("  Semester {n}: {name}", "  Semestre {n}: {name}"),
    "plan_course": ("  {code}  sections: {secs}", "  {code}  secciones: {secs}"),
    "cancelled_cp": ("Cancelled at the checkpoint. Nothing was enrolled.",
                     "Cancelado en el punto de control. No se matriculó nada."),
    "problem": ("\n  Problem: {e}", "\n  Problema: {e}"),
    "giving_up": ("Giving up. Screen snapshots are in {log}", "Me rindo. Las capturas de pantalla están en {log}"),
    "retrying": ("  Retrying in {s}s ({a}/{r})...", "  Intentando otra vez en {s}s ({a}/{r})..."),
    "result": ("\n===== RESULT =====", "\n===== RESULTADO ====="),
    "st_ENROLLED": ("ENROLLED", "MATRICULADO"),
    "st_ALREADY": ("ALREADY ENROLLED", "YA MATRICULADO"),
    "st_FAILED": ("FAILED", "NO SE PUDO"),
    "st_NOT TRIED": ("NOT TRIED", "NO SE INTENTÓ"),
    "section_word": (" section {sec}", " sección {sec}"),
    "snapshots": ("\nScreen snapshots saved to {log}", "\nCapturas de pantalla guardadas en {log}"),
    "double_check": ("Always double-check your schedule in RUMAD / the student portal.",
                     "Siempre verifica tu horario en RUMAD / el portal estudiantil."),
    # curriculum
    "opening_info": ("  Opening 'Ver otra informacion'...", "  Abriendo 'Ver otra información'..."),
    "no_info_menu": ("'Ver otra informacion' menu never appeared.", "El menú 'Ver otra información' nunca apareció."),
    "opening_curr": ("  Opening 'Curriculo'...", "  Abriendo 'Currículo'..."),
    "curr_wait": ("  Checking your curriculum (RUMAD can take a minute or two, please wait)...",
                  "  Cotejando tu currículo (RUMAD puede tardar un minuto o dos, espera)..."),
    "still_waiting": ("    still waiting ({s}s)...", "    todavía esperando ({s}s)..."),
    "curr_timeout": ("The curriculum never appeared after 5 minutes.",
                     "El currículo nunca apareció después de 5 minutos."),
    "info_rejected": ("RUMAD didn't accept the personal info (still on the form). Check your info with --setup.",
                      "RUMAD no aceptó la información personal (sigue en el formulario). Revisa tu información con --setup."),
    "page_read": ("  Read page {n}.", "  Página {n} leída."),
    "curr_title": ("\n===== CURRICULUM (unofficial) =====", "\n===== CURRÍCULO (no oficial) ====="),
    "curr_empty": ("  No courses found on the curriculum pages. See the log.",
                   "  No se encontraron cursos en las páginas del currículo. Mira el log."),
    "curr_sem1": ("    First semester:", "    Primer semestre:"),
    "curr_sem2": ("    Second semester:", "    Segundo semestre:"),
    "curr_taken": ("sec {sec}  grade {grade}  ({session})", "sec {sec}  nota {grade}  ({session})"),
    "curr_pending": ("not taken yet", "no tomado todavía"),
    "curr_legend": ("\n  Marks:", "\n  Marcas:"),
    "mark_^": ("Specialty course", "Curso de especialidad"),
    "mark_@": ("Professional elective", "Electiva profesional"),
    "mark_?": ("Recommended elective", "Electiva recomendada"),
    "mark_+": ("Free elective", "Electiva libre"),
    "mark_%": ("Physical education", "Educación física"),
    "mark_/": ("Language elective", "Electiva de idiomas"),
    "mark_!": ("Natural sciences", "Ciencias naturales"),
    "mark_&": ("Socio-humanistic", "Socio-humanísticas"),
    "curr_failed": ("Couldn't read your curriculum. Screen snapshots are in {log}",
                    "No se pudo leer tu currículo. Las capturas de pantalla están en {log}"),
    "cancelled": ("\nCancelled.", "\nCancelado."),
}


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


class UserCancelled(Exception):
    """The user answered "no" at the checkpoint."""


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


def save_credentials(creds, path, quiet=False):
    with open(path, "w") as f:
        json.dump(creds, f, indent=2)
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)  # only you can read it
    except OSError:
        pass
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
    def connect(self):
        sock = socket.create_connection((HOST, PORT), timeout=20)
        tr = paramiko.Transport(sock)
        tr.start_client(timeout=20)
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
        self.transport = tr
        self.chan = tr.open_session()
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
                try:
                    text = data.decode("utf-8")
                except UnicodeDecodeError:
                    text = data.decode("latin-1")  # RUMAD (OpenVMS) sends Ó as one Latin-1 byte
                self.stream.feed(text)
                got = True
            elif self.chan.exit_status_ready() or self.chan.closed:
                raise EnrollError(t("conn_closed"))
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

    def on_info_screen(self):
        """The personal-info screen, where pressing Enter is forbidden."""
        return re.search(r"NO\s+OPRIMIR\s+TECLA", self.ntext()) is not None

    def send(self, keys, note=""):
        if ("\r" in keys or "\n" in keys) and self.on_info_screen():
            raise EnrollError(t("no_enter_guard"))
        if self.verbose:
            shown = self.mask(keys)
            print(f"    > send {shown!r} {note}")
        self.chan.send(keys)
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

    def key_then_maybe_enter(self, key, expect, timeout=4):
        """Press a menu key. If the next screen doesn't show up, press Enter too."""
        self.send(key)
        if self.wait_for(*expect, timeout=timeout):
            return True
        self.send("\r", "(Enter)")
        return self.wait_for(*expect, timeout=timeout + 6) is not None

    # ---- the enrollment flow ----------------------------------------------
    def wait_main_menu(self):
        print(t("wait_menu"))
        if not self.wait_for(r"OPCION DESEADA", r"MENU PRINCIPAL", timeout=30):
            self.fail(t("no_menu"))
        self.dump("main menu")

    def wait_info_screen(self, closed_pattern=None):
        """Wait for the personal-info form. Returns once it's on screen."""
        # Careful: the main menu itself says "Modificar Codigo de Acceso Permanente",
        # so "ACCESO PERMANENTE" only counts once the main menu is gone. Typing
        # personal info into a menu would pick random menu options.
        end = time.time() + 20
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
                self.send(ch)
            time.sleep(0.4)
            self._pump(0.3)

    def login_to_matricula(self, creds, semester):
        print(t("opening"))
        # RUMAD menus react to the key alone. No Enter here: it would land on the
        # personal-info form, where Enter is forbidden.
        self.send("2")
        self.wait_info_screen(closed_pattern=r"NO\s+ESTA\s+DISPONIBLE")
        self.enter_personal_info(creds)

        if not self.wait_for(r"INDIQUE SEMESTRE", r"1\s*=\s*1ER SEM", timeout=30):
            self.fail(t("no_sem_menu"))
        self.dump("semester menu")

        print(t("choosing_sem", n=semester, name=semesters()[semester]))
        if not self.key_then_maybe_enter(semester, [r"A\s*=\s*ALTA", r"INDIQUE\s*:"]):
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

    def bottom_message(self):
        """The last few non-empty lines - where RUMAD shows messages and prompts."""
        lines = [l.strip() for l in self.screen.display
                 if l.strip() and not re.fullmatch(r"\d{1,2}\.", l.strip())]
        return " | ".join(lines[-3:])

    def alta(self, courses):
        print(t("starting_alta"))
        if not self.key_then_maybe_enter("A", [r"ABREVIATURA"]):
            self.fail(t("no_alta"))
        self.dump("alta prompt")

        results = {}
        for code, sections in courses:
            if self.is_enrolled(code):
                print(t("already", code=code))
                results[code] = ("ALREADY", None)
                continue

            done = False
            for sec in sections:
                print(t("trying", code=code, sec=sec), end=" ", flush=True)
                if not re.search(r"ABREVIATURA", self.ntext()):
                    self.wait_for(r"ABREVIATURA", timeout=10)
                self.send(code + "\r")
                if not self.wait_for(r"SECCI.N SELECCIONADA", timeout=10):
                    msg = self.bottom_message()
                    print(t("not_accepted", msg=msg))
                    self.dump(f"{code} not accepted")
                    results[code] = ("FAILED", msg)
                    break  # course itself is the problem; no point trying other sections

                self.send(sec + "\r")
                self.settle(quiet=1.5)
                if self.is_enrolled(code, sec):
                    print(t("enrolled_now"))
                    self.dump(f"{code} {sec} enrolled")
                    results[code] = ("ENROLLED", sec)
                    done = True
                    break

                msg = self.bottom_message()
                print(t("no_arrow", msg=msg))
                self.dump(f"{code} {sec} failed")
                results[code] = ("FAILED", msg)
                # If RUMAD is still asking for a section, go back to the course prompt.
                if re.search(r"SECCI.N SELECCIONADA", self.ntext()):
                    self.send("CAN\r", "(back)")
                    self.wait_for(r"ABREVIATURA", timeout=10)
            if not done and code not in results:
                results[code] = ("FAILED", self.bottom_message())

        self.send("FIN\r", "(finish Alta)")
        self.wait_for(r"A\s*=\s*ALTA", r"INDIQUE\s*:", timeout=10)
        self.dump("after FIN")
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
        except EnrollError:
            pass  # server already closed - that's fine

    def logout(self):
        """Back out politely, like the guide asks (S = salir, 0 = salir del sistema)."""
        if self.on_info_screen():
            return  # typing S/Enter there would go into the form; just disconnect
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
    print(t("waiting_until", when=f"{target:%Y-%m-%d %H:%M}"))
    while True:
        left = (target - dt.datetime.now()).total_seconds()
        if left <= 0:
            return
        print(f"\r  {int(left // 3600):02d}:{int(left % 3600 // 60):02d}:{int(left % 60):02d} {t('left')}   ",
              end="", flush=True)
        time.sleep(min(left, 1))


def confirm_checkpoint(semester, courses):
    """Logged in, nothing sent yet: show the plan and ask before enrolling."""
    print(t("checkpoint"))
    print(t("logged_in", host=HOST))
    print(t("will_try", n=semester, name=semesters()[semester]))
    for code, secs in courses:
        backups = t("backups", secs=", ".join(secs[1:])) if len(secs) > 1 else ""
        print(t("plan_line", code=code, sec=secs[0], backups=backups))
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


def main():
    ap = argparse.ArgumentParser(description="Auto-enroll in UPRM courses through RUMAD.")
    ap.add_argument("-s", "--semester", choices=SEMESTERS, help="1=Aug-Dec, 2=Jan-May, 3=summer 1, 4=summer 2")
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
    ap.add_argument("-y", "--yes", action="store_true",
                    help="skip the 'Proceed with enrollment? (y/n)' checkpoint after logging in")
    ap.add_argument("--curriculum", "--curriculo", action="store_true",
                    help="log in, show your curriculum (Ver otra informacion -> Curriculo) and exit. Enrolls nothing")
    ap.add_argument("--lang", choices=["en", "es"],
                    help="language for this run: en=English, es=Spanish (default: the one chosen in --setup)")
    ap.add_argument("-v", "--verbose", action="store_true", help="print every key sent and save SSH details to rumad_ssh_debug.log")
    args = ap.parse_args()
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
        except (EnrollError, paramiko.SSHException, OSError) as e:
            print(t("problem", e=e))
            print(t("curr_failed", log=args.log))
            sys.exit(1)
        print_curriculum(rows)
        print(t("snapshots", log=args.log))
        return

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

    if args.start_at:
        wait_until(args.start_at)
        print()

    attempt = 0
    while True:
        try:
            results = run_once(creds, semester, courses, args)
            break
        except UserCancelled:
            print(t("cancelled_cp"))
            return
        except (EnrollError, paramiko.SSHException, OSError) as e:
            attempt += 1
            print(t("problem", e=e))
            if attempt > args.retries:
                print(t("giving_up", log=args.log))
                sys.exit(1)
            print(t("retrying", s=args.retry_delay, a=attempt, r=args.retries))
            time.sleep(args.retry_delay)

    print(t("result"))
    for code, _ in courses:
        status, detail = results.get(code, ("NOT TRIED", None))
        extra = t("section_word", sec=detail) if status == "ENROLLED" else (f"  ({detail})" if detail else "")
        print(f"  {code}: {t('st_' + status)}{extra}")
    print(t("snapshots", log=args.log))
    print(t("double_check"))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(t("cancelled"))
