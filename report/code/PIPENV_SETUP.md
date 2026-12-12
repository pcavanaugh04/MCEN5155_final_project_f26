# Getting Set Up with Pipenv

This project uses **[Pipenv](https://pipenv.pypa.io/)** to manage Python packages. Pipenv gives everyone on the team the **same Python version and the exact same package versions**, so code that runs on one laptop runs on all of them.

You only need to do the one-time setup once. After that, the daily workflow is two or three commands.

---

## What the files are

| File | What it does | Edit by hand? |
|------|--------------|---------------|
| `Pipfile` | Lists the packages we depend on (e.g. `openvcad`) and the Python version (**3.12**). | Rarely. Use `pipenv install` instead. |
| `Pipfile.lock` | Records the exact version and hash of every package, including dependencies of dependencies. This is what keeps everyone in sync. | **Never.** Pipenv generates it. |
| `.venv/` | Your local virtual environment, where packages are installed. | No. **Do not commit it.** |

Commit both `Pipfile` and `Pipfile.lock` whenever they change. Don't commit `.venv/`.

---

## One-time setup

### 1. Install Python 3.12

The project requires **Python 3.12**. Check what you have:

**Windows (PowerShell):**
```powershell
py -3.12 --version
```

**macOS / Linux:**
```bash
python3.12 --version
```

If that fails, install 3.12:
- **Windows:** download it from [python.org/downloads](https://www.python.org/downloads/). In the installer, check **"Add python.exe to PATH"**.
- **macOS:** `brew install python@3.12`, or use the python.org installer.
- **Linux:** use your package manager (e.g. `sudo apt install python3.12 python3.12-venv`).

### 2. Install Pipenv

**Windows (PowerShell):**
```powershell
py -m pip install --user pipenv
```

**macOS / Linux:**
```bash
python3 -m pip install --user pipenv
```

Check that it worked:
```powershell
pipenv --version
```

> **"pipenv is not recognized" / "command not found"?** The `--user` install folder isn't on your PATH. You can either:
> - run Pipenv through Python instead: `py -m pipenv ...` (Windows) or `python3 -m pipenv ...` (macOS/Linux). This works everywhere, so you can use it for every command in this guide; or
> - add the folder pip printed in its warning (e.g. `...\Python312\Scripts` on Windows, `~/.local/bin` on macOS/Linux) to your PATH, then open a new terminal.

### 3. (Recommended) Keep the environment inside the project folder

By default Pipenv puts the virtual environment somewhere in your user folder. To keep it in `.venv/` inside the repo, where VS Code finds it automatically, set this environment variable once:

**Windows (PowerShell). Persists for future terminals:**
```powershell
[Environment]::SetEnvironmentVariable("PIPENV_VENV_IN_PROJECT", "1", "User")
```
Close and reopen your terminal afterwards.

**macOS / Linux.** Add this line to `~/.zshrc` or `~/.bashrc`:
```bash
export PIPENV_VENV_IN_PROJECT=1
```

### 4. Clone the repo and install the packages

```powershell
git clone <repo-url>
cd MCEN5155_final_project_f26
pipenv sync --dev
```

`pipenv sync` installs **exactly** what's in `Pipfile.lock` and doesn't change anything. It's the safest command for a first-time setup. It can take a few minutes the first time.

### 5. Check that it works

```powershell
pipenv run python -c "import pyvcad; print('OpenVCAD OK')"
```

If you see `OpenVCAD OK`, you're done. 🎉

---

## Daily workflow

### Running code

Pick one of the two options:

**Option A: prefix commands with `pipenv run`**
```powershell
pipenv run python my_script.py
```

**Option B: activate the environment for the whole terminal session**
```powershell
pipenv shell
python my_script.py
# ...more commands...
exit          # leave the environment when you're done
```

### After pulling changes

If someone else added a package, `Pipfile.lock` will have changed. Sync your environment:
```powershell
git pull
pipenv sync --dev
```
Rule of thumb: **if `Pipfile.lock` changed in a pull, run `pipenv sync --dev`.**

### Adding a new package

```powershell
pipenv install numpy            # a package the project needs to run
pipenv install --dev pytest     # a tool only needed for development/testing
```
This updates `Pipfile` **and** `Pipfile.lock`. Commit both in the same commit:
```powershell
git add Pipfile Pipfile.lock
git commit -m "Add numpy"
```

### Removing a package

```powershell
pipenv uninstall numpy
```
Then commit `Pipfile` and `Pipfile.lock`.

---

## Using VS Code

1. Open the project folder in VS Code.
2. Press `Ctrl+Shift+P` (`Cmd+Shift+P` on macOS) → **Python: Select Interpreter**.
3. Choose the one in `.venv` (it shows something like `Python 3.12.x ('.venv': pipenv)`).

If it isn't listed, run `pipenv --py` in a terminal to get the path, then choose **Enter interpreter path...** and paste it.

Jupyter notebooks: select the same `.venv` interpreter as the kernel. If no kernel is available, run `pipenv install --dev ipykernel`.

---

## Command cheat sheet

| Task | Command |
|------|---------|
| First-time install / after a pull | `pipenv sync --dev` |
| Run a script | `pipenv run python script.py` |
| Open a shell inside the env | `pipenv shell` (leave with `exit`) |
| Add a package | `pipenv install <name>` |
| Add a dev-only package | `pipenv install --dev <name>` |
| Remove a package | `pipenv uninstall <name>` |
| Show installed packages | `pipenv graph` |
| Where is the env's Python? | `pipenv --py` |
| Delete the env (to rebuild it) | `pipenv --rm` |

---

## Troubleshooting

**`Warning: Python 3.12 was not found on your system`**
Install Python 3.12 (step 1). If it's installed but not found, point Pipenv at it explicitly:
```powershell
pipenv --python "C:\path\to\Python312\python.exe"
```

**`Pipfile.lock out of date` or a hash mismatch error**
Someone edited `Pipfile` without re-locking. Run `pipenv lock`, then `pipenv sync --dev`, and commit the updated `Pipfile.lock`.

**Merge conflict in `Pipfile.lock`**
Don't fix it by hand. Resolve the conflict in `Pipfile` (if there is one), then regenerate the lock file:
```powershell
git checkout --theirs Pipfile.lock
pipenv lock
git add Pipfile Pipfile.lock
```

**Something is badly broken**
Start the environment over:
```powershell
pipenv --rm
pipenv sync --dev
```

**`pip install` didn't seem to do anything**
Use `pipenv install` instead of `pip install`. Plain `pip` either installs into the wrong Python or skips the lock file, so your teammates won't get the package.

---

## The golden rules

1. Use `pipenv install`, **not** `pip install`.
2. Always commit `Pipfile` and `Pipfile.lock` together.
3. Never commit `.venv/`.
4. Run `pipenv sync --dev` after pulling changes to `Pipfile.lock`.
