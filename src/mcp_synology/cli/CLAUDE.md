# CLI

The repository's `CLAUDE.md` has the rules for the whole project; this file has the rest for this folder.

These rules bind the commands, and their detail is in `../core/CLAUDE.md`. Read the section named before changing the file:

- **Every line goes through `output.py` `say()`**, which masks credentials and shows terminal escapes; every log handler uses `logging_.py` `RedactingFormatter` ("Class entry points", credentials). Guard: `tests/test_redaction_sinks.py`
- **A config is loaded only through `startup.py` `load_or_exit`**, so `serve`, `check` and `setup` accept the same ones ("Config"). Guard: `tests/core/test_config_parity.py`
- **The update check's state file is best effort** (`version.py` `update_state`): a home that can't be written never stops a command, and no network call runs inside its lock ("Config")
- **`setup` stores credentials last**: it logs in and out, asks its last question, writes the config file, then the keyring (`docs/specs/architecture.md`)
- `--version` must not load pydantic: import a config module inside the function that needs it
- `-v` and `SYNOLOGY_LOG_LEVEL`: "Logging"
