"""The bot must run at most once, whichever API worker process starts or stops it."""
import os
import subprocess
import sys
from pathlib import Path

import psutil
import pytest

BACKEND = Path(__file__).resolve().parents[1]
CHILD = ("import os\nfrom app import whatsapp_ctl as w\nw.start_bot()\n"
         "print(w._bot_process().pid, flush=True)\nos._exit(0)\n")  # _exit: skip shutdown, like a live worker


@pytest.fixture
def env(tmp_path):
    bot_dir = tmp_path / "botdir"
    (bot_dir / "bot").mkdir(parents=True)
    (bot_dir / "bot" / "__main__.py").write_text("import time\ntime.sleep(120)\n")
    return {**os.environ, "DATA_DIR": str(tmp_path / "data"), "WHATSAPP_BOT_DIR": str(bot_dir),
            "WHATSAPP_BOT_PYTHON": sys.executable, "DEVICE_API_KEY": "k", "WHATSAPP_AUTOSTART": "false"}


def _worker(env, code=CHILD):
    return subprocess.Popen([sys.executable, "-c", code], cwd=BACKEND, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def test_concurrent_workers_start_one_bot_and_another_stops_it(env):
    workers = [_worker(env) for _ in range(4)]
    outs = [w.communicate(timeout=120) for w in workers]
    pids = {o.strip() for o, _ in outs}
    assert len(pids) == 1, outs
    pid = int(pids.pop())
    try:
        assert psutil.pid_exists(pid)
        stop = _worker(env, "from app import whatsapp_ctl as w\nw.stop_bot()\nprint(w._running())\n")
        out, err = stop.communicate(timeout=60)
        assert out.strip() == "False", err
        assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    finally:
        if psutil.pid_exists(pid):
            psutil.Process(pid).kill()


def test_stale_pid_file_is_ignored(env):
    data = Path(env["DATA_DIR"]) / "whatsapp"
    data.mkdir(parents=True)
    (data / "bot.pid").write_text(f"{os.getpid()} 1.0")  # live PID but wrong start time = reused PID
    out, err = _worker(env, "from app import whatsapp_ctl as w\nprint(w._running())\n").communicate(timeout=60)
    assert out.strip() == "False", err


def test_off_switch_stops_the_bot_and_keeps_it_off(env):
    code = ("from pathlib import Path\nfrom fastapi import HTTPException\nfrom app import whatsapp_ctl as w\n"
            "w.start_bot(); assert w._running()\n"
            "w.set_enabled(w.Power(enabled=False), None); assert not w._running() and not w.bot_enabled()\n"
            "try:\n    w.start_bot(); print('started')\nexcept HTTPException as e:\n    print(e.status_code)\n"
            "(w.DATA / 'whatsapp_session.db').write_text('x'); w.autostart(); print(w._running())\n"
            "print(w.set_enabled(w.Power(enabled=True), None)['running']); w.stop_bot()\n")
    env = {**env, "WHATSAPP_AUTOSTART": "true"}
    out, err = _worker(env, code).communicate(timeout=120)
    assert out.split() == ["409", "False", "True"], err
