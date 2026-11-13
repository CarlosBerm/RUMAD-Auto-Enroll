# RUMAD Auto-Enroll (UPRM Matrícula)

A Python script that does your *matrícula* in RUMAD for you. It does the same steps as the PuTTY guide, but without you typing anything:

1. It connects to `rumad.uprm.edu` over SSH and logs in as `estudiante`.
2. It opens **2. Selección de Secciones (Matrícula)**.
3. It types your student ID, access code, last 4 of your SSN and date of birth.
4. It picks the semester.
5. It does **A = Alta** for every course you list. If a section doesn't work, it tries your backup sections.
6. It types `FIN`, then backs out with `S` and `0` (it never just closes the window).
7. It prints a summary of what got enrolled and what didn't.

You set up your login info **once**. Every semester after that, you only change the course list and the semester number.

---

## 1. One-time setup

### Install Python
- **Windows:** download Python 3 from <https://www.python.org/downloads/>. During install, **check "Add Python to PATH"**.
- **Mac:** Python 3 is usually already installed. Check with `python3 --version`.

### Install the two libraries the script uses
Open a terminal (Windows: *Command Prompt* or *PowerShell*; Mac: *Terminal*), go to the folder with the script, and run:

```
pip install paramiko pyte
```
(On Mac, use `pip3` if `pip` doesn't work. On Windows, try `py -m pip install paramiko pyte` if that fails.)

You do **not** need PuTTY. The script makes the SSH connection itself.

### Save your login info
```
python rumad_enroll.py --setup
```
It asks for:

| Field | Example | Notes |
|---|---|---|
| Student ID | `802999999` | 9 digits |
| Permanent access code | `1234` | hidden while typing |
| Last 4 of SSN | `1234` | hidden while typing |
| Date of birth | `01312005` | MMDDYYYY, no slashes |

This creates `credentials.json` next to the script. **This file holds personal info.** Don't share it, upload it to GitHub, or send it to anyone. If you'd rather not save it, skip `--setup`. The script will ask for the info each time and offer to save it.

---

## 2. Each semester

### Option A: put the courses on the command line
```
python rumad_enroll.py -s 2 -c HUMA3112:001D,002D -c INGL3101:010 -c MATE3031:001,040
```

### Option B: use a courses file (easier to reuse)
Copy `courses.example.txt` to `courses.txt` and edit it:
```
HUMA3112:001D,002D
INGL3101:010
MATE3031:001,040,060
```
Then run:
```
python rumad_enroll.py -s 2 -f courses.txt
```

### Option C: just run it and answer the questions
```
python rumad_enroll.py
```

### How to write a course
`COURSE:SECTION,BACKUP,BACKUP...`
- **COURSE** is 4 letters + 4 numbers, no space: `HUMA3112`
- **SECTION** is exactly as RUMAD shows it: `001D`, `010`, `040L`...
- Backups are tried **in order**. The script stops at the first one that works.

### Semester numbers (`-s`)
| `-s` | Term |
|---|---|
| `1` | First semester (August–December) |
| `2` | Second semester (January–May) |
| `3` | First summer / extended summer |
| `4` | Second summer / early admission |

---

## 3. Start right when your enrollment window opens

Use `--start-at` to make the script wait until your turn. Use `--retries` to keep trying if RUMAD isn't letting people in yet:
```
python rumad_enroll.py -s 2 -f courses.txt --start-at "2026-11-20 07:00" --retries 15 --retry-delay 20
```
- The time uses your computer's clock, in 24-hour format.
- Leave the computer on and awake, with the terminal open.
- With `--retries 15 --retry-delay 20` it keeps trying for about 5 minutes if the login fails.

---

## 4. Reading the result

At the end you'll see something like:
```
===== RESULT =====
  HUMA3112: ENROLLED section 001D
  MATE3031: ENROLLED section 040
  INGL3101: FAILED  (SECCION CERRADA)
```
- **ENROLLED**: the course showed up in your RUMAD list.
- **ALREADY**: it was already in your list, so the script skipped it.
- **FAILED**: none of your sections worked. The message is whatever RUMAD showed. **"Curso No Grado"** means you need to contact your department or file a ticket for *ajustes* (same as in the PuTTY guide).

**Always double-check your final schedule in RUMAD or the student portal.**

---

## 5. If something goes wrong

- Each run saves "screenshots" of every RUMAD screen to **`rumad_log.txt`**. Your ID, access code, SSN digits and birth date are replaced with `****` in that file. Look through it before sharing it anyway.
- Run with `-v` to see every key the script sends.
- **"Semester menu never appeared"**: your login info is probably wrong. Run `--setup` again.
- **"Personal-info screen never appeared"**: enrollment is probably closed right now, or it isn't your turn yet.
- **"Could not log in as 'estudiante'"**: RUMAD is down or blocking connections. Try again later or use `--retries`.
- If RUMAD changes its screens, the script can get stuck. Send `rumad_log.txt` to whoever maintains the script so the screen text it looks for can be updated.

### All options
```
python rumad_enroll.py --help
```
| Option | What it does |
|---|---|
| `-s N` | semester (1–4) |
| `-c COURSE:SEC,...` | a course (repeat for each one) |
| `-f FILE` | read courses from a file |
| `--setup` | save login info and exit |
| `--creds PATH` | use a different credentials file (handy if two people share a computer) |
| `--start-at "YYYY-MM-DD HH:MM"` | wait until that time |
| `--retries N` / `--retry-delay S` | retry if connecting or logging in fails |
| `--log PATH` | where to save screen snapshots |
| `-v` | print every key sent |

---

## Notes
- The script only does **Alta** (enroll). For **Baja** (drop) or **Cambio** (change section), use PuTTY as shown in the guide.
- Don't run several copies at the same time with the same account.
- Use this for your own enrollment only. Help/contact for RUMAD itself: CTI-RUM, (787) 832-4040 ext. 2009/2051/2055, computacion@uprm.edu.
