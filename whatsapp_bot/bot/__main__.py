"""Entry point: python -m bot"""
from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path

from .api_client import AttendanceApi
from .config import Config, ConfigError
from .employees import EmployeeDirectory, EmployeeFileError
from .handler import AttendanceHandler
from .media import sweep_temp
from .state import StateStore


def setup_logging(cfg: Config) -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(cfg.log_level)
    for h in (logging.StreamHandler(),
              logging.handlers.RotatingFileHandler(cfg.data_dir / "bot.log", maxBytes=5_000_000,
                                                   backupCount=5, encoding="utf-8")):
        h.setFormatter(fmt)
        root.addHandler(h)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # keeps URLs/keys out of logs


def main() -> int:
    try:
        cfg = Config.from_env(Path(".env"))
        employees = EmployeeDirectory.from_csv(cfg.employees_file)
    except (ConfigError, EmployeeFileError) as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    setup_logging(cfg)
    log = logging.getLogger("bot")
    log.info("Loaded %d authorized employees", len(employees))
    sweep_temp(cfg.temp_dir, older_than_s=0)
    state = StateStore(cfg.state_db)
    state.purge()
    api = AttendanceApi(cfg.api_base_url, cfg.api_key, cfg.api_timeout, cfg.api_retries)
    from .chatlog import ChatLog
    handler = AttendanceHandler(cfg, employees, api, state, chatlog=ChatLog(api.save_chat, api.save_chat_media))
    from .wa_adapter import run  # imported late so tests do not need the native library
    try:
        run(cfg, handler)
    except KeyboardInterrupt:
        log.info("Stopped")
    finally:
        api.close()
        state.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
