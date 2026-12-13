# RUMAD Auto-Enroll (UPRM Matrícula)

A Python script that does your *matrícula* in RUMAD for you. It does the same steps as the [PuTTY guide](How-To-Use-PuTTY-for-Enrollment.pdf), but you only have to confirm once:

1. It connects to `rumad.uprm.edu` over SSH and logs in as `estudiante`.
   - **Checkpoint:** it shows the semester and courses it's about to try and asks `Proceed with enrollment? (y/n)`. Nothing is entered until you type `y`. `n` stops without enrolling. Normally this happens right after logging in; with `--start-at` it happens **before** the wait.
2. It opens **2. Selección de Secciones (Matrícula)**.
3. It types your student ID, access code, last 4 of your SSN and date of birth.
4. It picks the semester.
5. It does **A = Alta** for every course you list. If a section doesn't work, it tries your backup sections.
6. It types `FIN`, then backs out with `S` and `0` (it never just closes the window).
7. It prints a summary of what got enrolled and what didn't.

You set up your login info **once**. Every semester after that, you only change the course list and the semester number.

---

## Why use this instead of PuTTY?

PuTTY works fine, and the script does the same steps you'd do by hand. The difference is what happens when your enrollment window opens and everyone is trying to get the same sections.

- **It's faster when it counts.** Popular sections can fill up in the first minutes. By hand, you're typing your ID, access code, SSN digits, birth date, semester and every course and section while the clock runs. The script types all of it in seconds, the moment RUMAD lets you in.
- **It starts on time by itself.** With `--start-at`, it waits until your turn (in Puerto Rico time, even if your computer is somewhere else) and starts right then. You don't have to sit there refreshing.
- **It keeps trying for you.** If RUMAD says it isn't your turn yet, or the connection drops, `--retries` reconnects and tries again instead of you logging back in over and over.
- **Backup sections are automatic.** If a section is closed or full, it moves on to the next one you listed right away. You don't have to look up another section number under pressure.
- **Fewer mistakes.** In RUMAD, pressing Enter in the wrong place (like on the personal-info screen, or after a menu key) can send you to the wrong screen. The script knows which screens need Enter and which don't. It also logs out properly with `S` and `0` instead of just closing the window.
- **No PuTTY needed.** PuTTY is mainly a Windows program. The script makes the SSH connection itself, so it works the same on Mac and Windows.
- **You see exactly what happened.** At the end you get a clear list of what got enrolled and what failed (with RUMAD's message), plus a log of every screen in `rumad_log.txt` if you need to check something.
- **You can test it before enrollment opens.** `--curriculum` logs in and shows your curriculum without enrolling anything, so you know your login info works before the day that matters.
- **You're still in control.** It shows you the semester and courses and asks `Proceed with enrollment? (y/n)` before it enters anything.

**When to use PuTTY instead:** the script only does **Alta** (enroll). For **Baja** (drop) or **Cambio** (change section), use PuTTY as shown in the [guide](How-To-Use-PuTTY-for-Enrollment.pdf). And if something looks off, you can always log in with PuTTY to check or fix things by hand.

---

## Easiest way: download the app (no Python needed)

1. Go to the [**Releases** page](https://github.com/CarlosBerm/RUMAD-Auto-Enroll/releases) of this repo (also linked on the right side of the GitHub page) and download:
   > **Only download the app from this repo's Releases page.** The app asks for your SSN digits and birth date, so a modified copy shared in a group chat or another site could steal them. See [Checking that your download is real](#checking-that-your-download-is-real-optional) below.
   - **Windows:** `RUMAD-Auto-Enroll-Windows.exe`
   - **Mac (M1 or newer):** `RUMAD-Auto-Enroll-Mac.zip`, then double-click it to unzip.
2. Make a folder for it (for example `Documents/RUMAD`) and move the app there. Your `courses.txt` and the log (`rumad_log.txt`) are saved **in the same folder as the app**. Your login info is saved in a private folder on your computer instead (see [Save your login info](#save-your-login-info) below).
3. Open it:
   - **Windows:** double-click it. Windows may say *"Windows protected your PC"*, because the app isn't signed (signing costs money). Click **More info → Run anyway**.
   - **Mac:** the first time, macOS blocks it with *"RUMAD-Auto-Enroll" Not Opened: Apple could not verify… is free of malware*, because the app isn't from a registered Apple developer (that costs $99/year). To allow it:
     1. Click **Done**, **not** *Move to Trash*.
     2. Open **System Settings → Privacy & Security** and scroll to the bottom. You'll see *"RUMAD-Auto-Enroll" was blocked…* with an **Open Anyway** button. Click it.
     3. Enter your Mac password, then click **Open** in the pop-up that follows.

     It opens in a Terminal window. You only do this once per download; after that, double-clicking works.

     **Or, from Terminal:** run `xattr -d com.apple.quarantine ` followed by the app's path (tip: type the command plus a space, then drag the app into the Terminal window), and press Enter. That removes the "downloaded from the internet" mark, and double-clicking works from then on.
4. A menu appears:
   ```
   1 = Enroll (Alta)
   2 = View my curriculum (enrolls nothing, good for testing)
   3 = Save / change my login info and language
   0 = Exit
   ```
   The first time, choose **3** to save your login info, then **2** to check that it works. On enrollment day, choose **1**. It asks for your courses, the semester, and (optionally) the time your turn starts, and waits until then. Read [Start right when your enrollment window opens](#3-start-right-when-your-enrollment-window-opens) below for tips.

**Your courses don't have to be typed every time.** After you type them, the app offers to save them to `courses.txt` in the same folder. Next time it shows that list and asks `Use these courses? (y/n)`: press Enter to use them, or `n` to type new ones. You can also open `courses.txt` in Notepad or TextEdit and change it (one course per line, like `HUMA3112:001D,002D`). If you edit it in TextEdit, keep it as plain text (**Format → Make Plain Text**).

### Checking that your download is real (optional)
Every [Release](https://github.com/CarlosBerm/RUMAD-Auto-Enroll/releases) includes a `SHA256SUMS.txt` file. Compare your download's fingerprint with the one listed there:
- **Windows (PowerShell):** `Get-FileHash RUMAD-Auto-Enroll-Windows.exe`
- **Mac (Terminal):** `shasum -a 256 RUMAD-Auto-Enroll-Mac.zip`

If they're different, don't open the file. If you have the GitHub CLI, `gh attestation verify <file> --repo CarlosBerm/RUMAD-Auto-Enroll` also proves that GitHub built the file from this repo's code.

The app does everything the Python script does. All the [`--options`](#all-options) below work with it too, from a terminal (ex. `RUMAD-Auto-Enroll.exe --curriculum`). If you use the app, you can skip sections [0](#0-get-the-code-onto-your-computer) and [1](#1-one-time-setup).

> **For the maintainer:** the apps are built by GitHub Actions ([`.github/workflows/build.yml`](.github/workflows/build.yml)). Push a tag (`git tag v1.0.0 && git push origin v1.0.0`) to build both and attach them to a new Release. Or run **Actions → Build apps → Run workflow** to get them as downloads on that run's page without making a Release. To build the Mac one locally: `pip install pyinstaller`, then `pyinstaller --onefile --name RUMAD-Auto-Enroll rumad_enroll.py`. The result is in `dist/`. A Windows `.exe` can only be built on Windows.

---

## 0. Get the code onto your computer

You need **Git** and **Python 3**:
- **Mac:** open *Terminal* and run `git --version` and `python3 --version`. If Git isn't installed, the Mac offers to install the developer tools. Click *Install*. If Python is missing, download it from <https://www.python.org/downloads/>.
- **Windows:** install Git from <https://git-scm.com/download/win> and Python 3 from <https://www.python.org/downloads/>. During the Python install, **check "Add Python to PATH"**.

Next, open a terminal in the folder where you want to **keep** the project. Git creates a `RUMAD-Auto-Enroll` folder inside whatever folder you're in when you clone. For example, to keep it in Documents:
- **Mac (Terminal):** `cd ~/Documents`
- **Windows (Command Prompt):** `cd %USERPROFILE%\Documents`

You can also open a terminal straight in a folder. On Mac, right-click the folder in Finder → **New Terminal at Folder**. On Windows, open the folder in File Explorer, type `cmd` in the address bar and press Enter.

Then clone the repo and go into its folder:
```
git clone https://github.com/CarlosBerm/RUMAD-Auto-Enroll.git
cd RUMAD-Auto-Enroll
```
(No Git? On the GitHub page, click **Code → Download ZIP**, unzip it, and open a terminal in that folder.)

To get updates later, run `git pull` inside the folder.

---

## 1. One-time setup

### Create a virtual environment and install the libraries
A virtual environment (`.venv`) is a private copy of Python just for this project. With one, the libraries always install into the same Python that runs the script, so you won't get "missing library" errors.

Inside the `RUMAD-Auto-Enroll` folder, run:

**Mac:**
```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

**Windows (Command Prompt):**
```
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```
(In PowerShell, use `.venv\Scripts\Activate.ps1`. If PowerShell blocks it, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or just use Command Prompt.)

When it's active, your prompt starts with **`(.venv)`**.

> **Every time you open a new terminal** to use the script, `cd` into the folder and activate the venv first:
> - Mac: `source .venv/bin/activate`
> - Windows: `.venv\Scripts\activate`
>
> After that, `python rumad_enroll.py ...` works the same on Mac and Windows. Every command in this README assumes the venv is active.

> **Using VS Code?** Open the `RUMAD-Auto-Enroll` folder with **File → Open Folder**. If the Python extension is installed, VS Code tries to activate `.venv` automatically in every new terminal (**Terminal → New Terminal**), so you can skip the activate command there. Check that the prompt starts with `(.venv)`. If it doesn't, press `Cmd+Shift+P` (Mac) or `Ctrl+Shift+P` (Windows), run **Python: Select Interpreter**, pick the one inside `.venv`, and open a new terminal.

You do **not** need PuTTY. The script makes the SSH connection itself.

### Save your login info
```
python rumad_enroll.py --setup
```
It asks for:

First it asks you to pick a language: `1` = English, `2` = Español. Everything the script prints from then on is in that language. The choice is saved, so it won't ask again.

| Field | Example | Notes |
|---|---|---|
| Student ID | `802999999` | 9 digits |
| Permanent access code | `1234` | hidden while typing |
| Last 4 of SSN | `1234` | hidden while typing |
| Date of birth | `01312005` | MMDDYYYY, no slashes |

This creates `credentials.json` in a private folder that only your user account can read and that isn't synced to OneDrive or iCloud:
- **Windows:** `%LOCALAPPDATA%\RUMAD-Auto-Enroll\credentials.json`
- **Mac:** `~/Library/Application Support/RUMAD-Auto-Enroll/credentials.json`

(Older versions saved it next to the script. It's moved to the private folder automatically the next time you run it.) **This file holds personal info.** Don't share it, upload it to GitHub, or send it to anyone. If you'd rather not save it, skip `--setup`. The script will ask for the info each time and offer to save it.

---

## 2. Each semester

First, open a terminal in the folder and activate the venv (`source .venv/bin/activate` on Mac, `.venv\Scripts\activate` on Windows). Using the [downloaded app](#easiest-way-download-the-app-no-python-needed)? Skip this section and just use the menu.

### Option A: put the courses on the command line
```
python rumad_enroll.py -s 2 -c HUMA3112:001D,002D -c INGL3101:010 -c MATE3031:001,040
```

### Option B: use a courses file (easier to reuse)
Copy [`courses.example.txt`](courses.example.txt) to `courses.txt` and edit it:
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

## View your curriculum

```
python rumad_enroll.py --curriculum
```
This logs in, opens **5. Ver otra información → 2. Currículo**, types your saved info, waits for RUMAD to check your curriculum (it can take a minute or two), reads every page, prints your courses (grade, section, session, or "not taken yet") and logs out. It never enrolls anything, so it's a safe way to test your setup before enrollment opens. `--curriculo` works too.

---

## 3. Start right when your enrollment window opens

Use `--start-at` to make the script wait until your turn. Use `--retries` to keep trying if RUMAD isn't letting people in yet:
```
python rumad_enroll.py -s 2 -f courses.txt --start-at "2026-11-20 07:00" --retries 30 --retry-delay 10
```
- The time is **Puerto Rico time (AST)** in 24-hour format, wherever your computer is. The script also shows it converted to your computer's time, so you can check it. Your computer's clock should be set automatically.
- It asks the checkpoint question **first**. Type `y`, and it waits, then enrolls without asking again.
- Leave the computer on and awake, with the terminal open and the lid open. On a Mac, put `caffeinate -is` before the command to stop it from sleeping (keep it plugged in).
- With `--retries 30 --retry-delay 10` it keeps trying for at least 5 minutes if RUMAD isn't open yet or the connection fails. Without `--retries` it gives up on the first failure.

---

## 4. Reading the result

At the end you'll see something like:
```
  ┌───────────────────┐   RESULT
  │ > FIN_            │   ──────
  │ HUMA3112 001D   ✓ │   ✓ Enrolled: 2
  │ MATE3031 040    ✓ │   ✗ Failed: 1
  │ INGL3101        ✗ │
  └─────────┬─────────┘
          ──┴──

  HUMA3112: ENROLLED section 001D
  MATE3031: ENROLLED section 040
  INGL3101: FAILED  (SECCION CERRADA)
```
- **ENROLLED**: the course showed up in your RUMAD list.
- **ALREADY**: it was already in your list, so the script skipped it.
- **FAILED**: none of your sections worked. The message is whatever RUMAD showed. **"Curso No Grado"** means you need to contact your department or file a ticket for *ajustes* (same as in the [PuTTY guide](How-To-Use-PuTTY-for-Enrollment.pdf)).

**Always double-check your final schedule in RUMAD or the student portal.**

---

## 5. If something goes wrong

- Each run saves "screenshots" of every RUMAD screen to **`rumad_log.txt`**. Your ID, access code, SSN digits and birth date are replaced with `****` in that file. Look through it before sharing it anyway.
- Run with `-v` to see every key the script sends.
- **"Semester menu never appeared"**: your login info is probably wrong. Run `--setup` again.
- **"Personal-info screen never appeared"**: enrollment is probably closed right now, or it isn't your turn yet.
- **"Could not log in as 'estudiante'"**: the SSH login itself failed, before any of your info was sent. The message lists what the server said for each login method. Run again with `-v`, then send that message and the file `rumad_ssh_debug.log` to whoever maintains the script. Also check whether `ssh estudiante@rumad.uprm.edu` (press Enter at the password prompt) works by hand.
- **"STOPPED: the server answering as rumad.uprm.edu is not the real RUMAD"**: the program checks RUMAD's identity before sending anything. Nothing was sent. The network you're on may be intercepting connections (common on some public Wi-Fi), so try another network, like your phone's hotspot. If it happens on every network, RUMAD may have changed its key. The maintainer should compare the new key with what PuTTY or `ssh estudiante@rumad.uprm.edu` shows and add it to `RUMAD_HOST_KEYS` in `rumad_enroll.py`.
- **"Incompatible ssh peer (no acceptable host key)"** or **"paramiko … is too new"**: you have a paramiko version that's too new. RUMAD uses an old SSH key type that paramiko 4+ no longer supports. With the venv active, run `pip install -r requirements.txt`. That installs the right version.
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
| `--start-at "YYYY-MM-DD HH:MM"` | wait until that Puerto Rico time |
| `--retries N` / `--retry-delay S` | retry if the connection or any RUMAD step fails |
| `--log PATH` | where to save screen snapshots |
| `-y` / `--yes` | skip the "Proceed with enrollment? (y/n)" checkpoint (it normally asks once: right after logging in, or before waiting when you use `--start-at`) |
| `--curriculum` | show your curriculum and exit (enrolls nothing) |
| `--lang en` / `--lang es` | use English or Spanish for this run only (normally it uses the language you picked in `--setup`) |
| `-v` | print every key sent and save SSH details to `rumad_ssh_debug.log` |

---

## Notes
- The script only does **Alta** (enroll). For **Baja** (drop) or **Cambio** (change section), use PuTTY as shown in the [guide](How-To-Use-PuTTY-for-Enrollment.pdf).
- Don't run several copies at the same time with the same account.
- Use this for your own enrollment only. Help/contact for RUMAD itself: CTI-RUM, (787) 832-4040 ext. 2009/2051/2055, computacion@uprm.edu.
