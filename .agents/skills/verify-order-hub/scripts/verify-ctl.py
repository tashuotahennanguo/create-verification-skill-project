#!/usr/bin/env python3
"""
verify-ctl.py - isolated end-to-end verification control for the Order Hub demo.

Designed for OpenCode agents. Every subcommand prints actionable output and
machine-readable JSON where practical. It never kills processes by name: only
PIDs recorded in the current run's state file are stopped, after their command
line is checked against the expected jar / RocketMQ entry point.

Python 3.8+ only (standard library).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ORDER_PORT_DEFAULT = 18080
PRICING_PORT_DEFAULT = 18082
NAMESRV_PORT_DEFAULT = 19876
BROKER_PORT_DEFAULT = 20911

DEFAULT_ORDER_JAR = "order-service/target/order-service-1.0.0-SNAPSHOT.jar"
DEFAULT_PRICING_JAR = "pricing-risk-service/target/pricing-risk-service-1.0.0-SNAPSHOT.jar"

IS_WINDOWS = os.name == "nt"


# ---------------------------------------------------------------------------
# small utilities
# ---------------------------------------------------------------------------

def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def eprint(*args) -> None:
    print(*args, file=sys.stderr)


def die(message: str, code: int = 2) -> "NoReturn":
    eprint(f"ERROR: {message}")
    sys.exit(code)


def run(cmd, cwd=None, timeout=120, input_bytes=None, env=None):
    """Run a command, return CompletedProcess with text decoded defensively."""
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        input=input_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
        env=env,
    )
    proc.out = proc.stdout.decode("utf-8", errors="replace") if proc.stdout else ""
    return proc


def powershell(script: str, timeout=30) -> str:
    proc = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=timeout)
    return proc.out.strip()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def find_root() -> Path:
    env_root = os.environ.get("VERIFY_ORDER_HUB_ROOT")
    if env_root:
        return Path(env_root).resolve()
    here = Path(__file__).resolve()
    for parent in [here.parent, *here.parents]:
        if (parent / "pom.xml").is_file() and (parent / "order-service").is_dir():
            return parent
    die("cannot locate repository root (no pom.xml + order-service above this script)")


ROOT = find_root()
STATE_ROOT = ROOT / ".verify"
EVIDENCE_ROOT = ROOT / ".verify-evidence"


def sanitize_run_id(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_]+", "_", value.strip())
    value = value.strip("_") or "run"
    return value[:40]


def state_dir(run_id: str) -> Path:
    return STATE_ROOT / sanitize_run_id(run_id)


def evidence_dir(run_id: str) -> Path:
    return EVIDENCE_ROOT / sanitize_run_id(run_id)


def current_run_file() -> Path:
    return STATE_ROOT / "current-run"


def read_current_run() -> str:
    if current_run_file().is_file():
        value = current_run_file().read_text(encoding="utf-8").strip()
        if value:
            return value
    return ""


def write_current_run(run_id: str) -> None:
    STATE_ROOT.mkdir(parents=True, exist_ok=True)
    current_run_file().write_text(run_id, encoding="utf-8")


def resolve_run_id(args, must_exist=True) -> str:
    run_id = getattr(args, "run_id", None) or os.environ.get("VERIFY_RUN_ID") or read_current_run()
    if not run_id:
        if must_exist:
            die("no active verification run. Run `verify-ctl.py launch` first, or pass --run-id.")
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + os.urandom(2).hex()
    run_id = sanitize_run_id(run_id)
    if must_exist and not (state_dir(run_id) / "state.json").is_file():
        die(f"run {run_id} has no state at {state_dir(run_id)}. Run launch first.")
    return run_id


def load_state(run_id: str) -> dict:
    path = state_dir(run_id) / "state.json"
    if not path.is_file():
        die(f"missing state file: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def save_state(run_id: str, state: dict) -> None:
    d = state_dir(run_id)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "state.json.tmp"
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(d / "state.json")


def resolve_evidence_path(run_id: str, value: str) -> Path:
    """--save values are relative to the run's evidence dir unless explicit."""
    p = Path(value)
    if p.is_absolute():
        return p
    parts = p.parts
    if parts and parts[0] == ".verify-evidence":
        return ROOT / p
    return evidence_dir(run_id) / p


def write_text_artifact(run_id: str, value: str, text: str) -> Path:
    path = resolve_evidence_path(run_id, value)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def write_json_artifact(run_id: str, value: str, payload) -> Path:
    return write_text_artifact(run_id, value, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def git(args) -> str:
    try:
        proc = run(["git", *args], cwd=ROOT, timeout=20)
        return proc.out.strip() if proc.returncode == 0 else ""
    except Exception:
        return ""


def detect_java() -> str:
    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        candidate = Path(java_home) / "bin" / ("java.exe" if IS_WINDOWS else "java")
        if candidate.is_file():
            return str(candidate)
    found = shutil.which("java")
    if not found:
        die("java not found on PATH and JAVA_HOME is not set")
    return found


def java_major(java: str) -> int:
    proc = run([java, "-version"], timeout=20)
    match = re.search(r'version "(\d+)', proc.out)
    return int(match.group(1)) if match else 0


def mvn_command() -> str:
    found = shutil.which("mvn.cmd" if IS_WINDOWS else "mvn") or shutil.which("mvn")
    if not found:
        die("mvn not found on PATH")
    return found


def mysql_command() -> str:
    found = shutil.which("mysql")
    if not found:
        die("mysql client not found on PATH")
    return found


# ---------------------------------------------------------------------------
# process / port helpers
# ---------------------------------------------------------------------------

def pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    if IS_WINDOWS:
        proc = run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], timeout=20)
        return str(pid) in proc.out and "No tasks" not in proc.out and "INFO:" not in proc.out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def process_cmdline(pid: int) -> str:
    if not pid_alive(pid):
        return ""
    if IS_WINDOWS:
        return powershell(
            f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}' "
            f"-ErrorAction SilentlyContinue).CommandLine"
        )
    proc = run(["ps", "-p", str(pid), "-o", "args="], timeout=20)
    return proc.out.strip()


def port_owner(port: int):
    if IS_WINDOWS:
        out = powershell(
            f"(Get-NetTCPConnection -State Listen -LocalPort {int(port)} "
            f"-ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty OwningProcess)"
        )
        try:
            return int(out.strip())
        except Exception:
            return None
    for cmd in (["lsof", "-ti", f"tcp:{int(port)}", "-sTCP:LISTEN"], ["ss", "-ltnp"]):
        try:
            proc = run(cmd, timeout=20)
        except Exception:
            continue
        if cmd[0] == "lsof":
            for line in proc.out.splitlines():
                line = line.strip()
                if line.isdigit():
                    return int(line)
        else:
            for line in proc.out.splitlines():
                if f":{port} " in line or f":{port}\t" in line:
                    m = re.search(r"pid=(\d+)", line)
                    if m:
                        return int(m.group(1))
    return None


def tcp_open(port: int, timeout=0.5) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def wait_port(port: int, timeout=60, label="") -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if tcp_open(port):
            return True
        time.sleep(0.5)
    return False


def wait_port_closed(port: int, timeout=30) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not tcp_open(port):
            return True
        time.sleep(0.5)
    return False


def stop_pid(pid: int, label: str, expected_substrings, timeout=15) -> dict:
    """Stop exactly one PID tree, after proving it is ours."""
    result = {"label": label, "pid": pid, "wasAlive": pid_alive(pid), "stopped": False, "detail": ""}
    if not result["wasAlive"]:
        result["stopped"] = True
        result["detail"] = "already gone"
        return result

    cmdline = process_cmdline(pid)
    result["cmdline"] = redact_text(cmdline)[:500]
    if expected_substrings and not any(s.lower() in cmdline.lower() for s in expected_substrings):
        result["detail"] = (
            "REFUSED: command line does not match this run. Expected one of "
            f"{list(expected_substrings)!r}."
        )
        return result

    if IS_WINDOWS:
        run(["taskkill", "/PID", str(pid), "/T"], timeout=30)
        deadline = time.time() + timeout
        while time.time() < deadline and pid_alive(pid):
            time.sleep(0.5)
        if pid_alive(pid):
            run(["taskkill", "/PID", str(pid), "/T", "/F"], timeout=30)
            time.sleep(1.0)
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        deadline = time.time() + timeout
        while time.time() < deadline and pid_alive(pid):
            time.sleep(0.5)
        if pid_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
            time.sleep(0.5)

    result["stopped"] = not pid_alive(pid)
    result["detail"] = "stopped" if result["stopped"] else "still alive after kill attempts"
    return result


def redact_text(text: str) -> str:
    return re.sub(r"(?i)(--spring\.datasource\.password=)\S+", r"\1<redacted>", text or "")


def redact_command(cmd) -> str:
    return redact_text(" ".join(cmd))


def start_process(cmd, log_path: Path, env=None, cwd=None) -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = open(log_path, "ab")
    log_file.write(f"\n===== {now_iso()} START {redact_command(cmd)} =====\n".encode("utf-8"))
    log_file.flush()
    kwargs = dict(stdout=log_file, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=str(cwd or ROOT))
    if IS_WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, env=env, **kwargs)
    log_file.close()
    return proc.pid


def wait_log_pattern(path: Path, pattern: str, timeout=60) -> bool:
    regex = re.compile(pattern, re.IGNORECASE)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.is_file():
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except Exception:
                text = ""
            if regex.search(text):
                return True
        time.sleep(0.5)
    return False


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def http_json(url: str, method="GET", body=None, headers=None, timeout=15):
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    request = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    started = time.time()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            status = response.status
            resp_headers = dict(response.headers.items())
    except urllib.error.HTTPError as ex:
        raw = ex.read()
        status = ex.code
        resp_headers = dict(ex.headers.items()) if ex.headers else {}
    elapsed = int((time.time() - started) * 1000)
    text = raw.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(text) if text else None
    except Exception:
        parsed = None
    return {
        "status": status,
        "headers": resp_headers,
        "text": text,
        "json": parsed,
        "elapsedMs": elapsed,
    }


def health(url: str) -> dict:
    try:
        response = http_json(url, timeout=10)
    except Exception as ex:
        return {"ok": False, "error": str(ex), "status": None, "json": None}
    payload = response.get("json") or {}
    return {
        "ok": response["status"] == 200 and payload.get("status") == "UP",
        "status": response["status"],
        "json": payload,
    }


def auth_headers(user: str) -> dict:
    return {"Authorization": f"Bearer demo-token-{user}"}


def redact_headers(headers: dict) -> dict:
    redacted = {}
    for key, value in headers.items():
        if key.lower() in ("authorization", "x-user-id", "cookie", "set-cookie"):
            redacted[key] = "<redacted>"
        else:
            redacted[key] = value
    return redacted


# ---------------------------------------------------------------------------
# MySQL helpers
# ---------------------------------------------------------------------------

def mysql_config(run_id: str, state: dict) -> Path:
    db = state["db"]
    path = state_dir(run_id) / "mysql.cnf"
    if not path.is_file():
        content = (
            "[client]\n"
            f"host={db['host']}\n"
            f"port={db['port']}\n"
            f"user={db['user']}\n"
            f"password={db['password']}\n"
            "default-character-set=utf8mb4\n"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except Exception:
            pass
    return path


def mysql_run(run_id: str, state: dict, sql: str, database=None, timeout=60):
    cnf = mysql_config(run_id, state)
    cmd = [mysql_command(), f"--defaults-extra-file={cnf}", "--batch", "--raw"]
    if database:
        cmd.append(f"--database={database}")
    cmd.extend(["--execute", sql])
    proc = run(cmd, timeout=timeout)
    return proc


def mysql_query_table(run_id: str, state: dict, sql: str, database=None):
    cnf = mysql_config(run_id, state)
    cmd = [mysql_command(), f"--defaults-extra-file={cnf}", "--table", "--raw"]
    if database:
        cmd.append(f"--database={database}")
    cmd.extend(["--execute", sql])
    return run(cmd, timeout=60)


def mysql_query_tsv(run_id: str, state: dict, sql: str, database=None):
    cnf = mysql_config(run_id, state)
    cmd = [
        mysql_command(),
        f"--defaults-extra-file={cnf}",
        "--batch",
        "--raw",
        "--skip-column-names",
    ]
    if database:
        cmd.append(f"--database={database}")
    cmd.extend(["--execute", sql])
    return run(cmd, timeout=60)


# ---------------------------------------------------------------------------
# RocketMQ helpers
# ---------------------------------------------------------------------------

def detect_rocketmq_home() -> str:
    candidates = []
    env = os.environ.get("ROCKETMQ_HOME")
    if env:
        candidates.append(Path(env))
    for base in (Path("D:/CodeEnvironment"), Path("C:/CodeEnvironment"), Path("/opt"), Path.home()):
        try:
            if base.is_dir():
                candidates.extend(sorted(base.glob("rocketmq-*")))
        except Exception:
            pass
    for candidate in candidates:
        if (candidate / "bin").is_dir() and (candidate / "lib").is_dir():
            return str(candidate.resolve())
    return ""


def rocketmq_classpath(home: Path) -> str:
    sep = ";" if IS_WINDOWS else ":"
    return f"{home / 'conf'}{sep}{home / 'lib'}{os.sep}*"


def rocketmq_java_cmd(home: Path, java: str, user_home: Path, main_class: str, extra_args) -> list:
    logback = home / "conf" / (
        "rmq.namesrv.logback.xml" if "Namesrv" in main_class else "rmq.broker.logback.xml"
    )
    return [
        java,
        "-Xms256m", "-Xmx512m", "-XX:+UseG1GC",
        f"-Drocketmq.home.dir={home}",
        f"-Duser.home={user_home}",
        f"-Drmq.logback.configurationFile={logback}",
        "-cp", rocketmq_classpath(home),
        main_class,
        *extra_args,
    ]


def mqadmin_cluster_list(home: Path, java: str, state: dict, timeout=25):
    cmd = [
        java,
        "-Xms128m", "-Xmx256m",
        f"-Drocketmq.home.dir={home}",
        f"-Duser.home={state_dir(state['runId']) / 'rocketmq-home'}",
        "-cp", rocketmq_classpath(home),
        "org.apache.rocketmq.tools.command.MQAdminStartup",
        "clusterList", "-n", f"127.0.0.1:{state['ports']['namesrv']}",
    ]
    return run(cmd, timeout=timeout)


def mqadmin_create_topic(home: Path, java: str, state: dict, topic: str, cluster: str, timeout=30):
    cmd = [
        java,
        "-Xms128m", "-Xmx256m",
        f"-Drocketmq.home.dir={home}",
        f"-Duser.home={state_dir(state['runId']) / 'rocketmq-home'}",
        "-cp", rocketmq_classpath(home),
        "org.apache.rocketmq.tools.command.MQAdminStartup",
        "updateTopic",
        "-n", f"127.0.0.1:{state['ports']['namesrv']}",
        "-c", cluster,
        "-t", topic,
        "-r", "4",
        "-w", "4",
    ]
    return run(cmd, timeout=timeout)


# ---------------------------------------------------------------------------
# launch
# ---------------------------------------------------------------------------

def build_jars(run_id: str) -> dict:
    build_log = evidence_dir(run_id) / "launch" / "build.log"
    build_log.parent.mkdir(parents=True, exist_ok=True)
    cmd = [mvn_command(), "-q", "clean", "package", "-DskipTests"]
    print(f"[launch] building: {' '.join(cmd)}")
    started = time.time()
    proc = run(cmd, cwd=ROOT, timeout=900)
    text = proc.out
    build_log.write_text(f"$ {' '.join(cmd)}\n\n{text}\n\nexit={proc.returncode}\n", encoding="utf-8")
    if proc.returncode != 0:
        eprint(text[-4000:])
        raise RuntimeError(f"Maven build failed (see {build_log})")
    print(f"[launch] build OK in {int(time.time() - started)}s")
    return {"command": " ".join(cmd), "exit": 0, "log": str(build_log.relative_to(ROOT))}


def create_isolated_database(run_id: str, state: dict) -> dict:
    db = state["db"]
    init_sql_path = ROOT / "sql" / "init.sql"
    if not init_sql_path.is_file():
        raise RuntimeError(f"missing schema script: {init_sql_path}")
    raw = init_sql_path.read_text(encoding="utf-8")

    db_name = db["name"]
    if not re.fullmatch(r"order_hub_verify_[A-Za-z0-9_]+", db_name):
        raise RuntimeError(f"refusing to create unexpected database name: {db_name}")

    # Replace the shared database name everywhere the init script creates/uses it.
    transformed = re.sub(
        r"CREATE DATABASE IF NOT EXISTS `order_hub`",
        f"CREATE DATABASE IF NOT EXISTS `{db_name}`",
        raw,
    )
    transformed = transformed.replace("USE `order_hub`;", f"USE `{db_name}`;")
    if f"USE `{db_name}`;" not in transformed or "`order_hub`" in transformed:
        raise RuntimeError(
            "refusing to run sql/init.sql: database-name rewrite did not fully isolate "
            f"the script to {db_name!r}"
        )

    # Refuse silent reuse of a database from an earlier launch.
    exists = mysql_run(
        run_id,
        state,
        "SELECT SCHEMA_NAME FROM information_schema.SCHEMATA "
        f"WHERE SCHEMA_NAME='{db_name}';",
    )
    if db_name in exists.out:
        raise RuntimeError(
            f"database {db_name} already exists. Use a fresh run id or drop it manually."
        )

    # Mark ownership before running the script so a partially-created schema is
    # still cleaned up if initialization fails midway.
    state["db"]["createdByRun"] = True
    save_state(run_id, state)

    cnf = mysql_config(run_id, state)
    cmd = [mysql_command(), f"--defaults-extra-file={cnf}", "--default-character-set=utf8mb4"]
    proc = subprocess.run(
        cmd,
        input=transformed.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=120,
    )
    out = proc.stdout.decode("utf-8", errors="replace") if proc.stdout else ""
    init_evidence = evidence_dir(run_id) / "launch" / "db-init.txt"
    init_evidence.parent.mkdir(parents=True, exist_ok=True)
    init_evidence.write_text(
        f"database={db_name}\nsource={init_sql_path}\nexit={proc.returncode}\n\n{out}\n",
        encoding="utf-8",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"database initialization failed (see {init_evidence})")

    check = mysql_query_tsv(
        run_id,
        state,
        "SELECT 'products', COUNT(*) FROM t_product "
        "UNION ALL SELECT 'orders', COUNT(*) FROM t_order "
        "UNION ALL SELECT 'coupons', COUNT(*) FROM t_coupon;",
        database=db_name,
    )
    if check.returncode != 0:
        raise RuntimeError(f"seed verification query failed: {check.out}")
    if "products\t4" not in check.out or "orders\t2" not in check.out or "coupons\t3" not in check.out:
        raise RuntimeError(f"unexpected seed counts:\n{check.out}")
    return {"database": db_name, "seedCheck": check.out.strip(), "evidence": str(init_evidence.relative_to(ROOT))}


def launch_rocketmq(run_id: str, state: dict, java: str, timeout=90) -> dict:
    home_str = detect_rocketmq_home()
    if not home_str:
        raise RuntimeError(
            "RocketMQ home not found. Set ROCKETMQ_HOME or pass --no-mq to launch "
            "without the order-events feature."
        )
    home = Path(home_str).resolve()
    state_dir(run_id).mkdir(parents=True, exist_ok=True)
    mq_state = state_dir(run_id) / "rocketmq"
    mq_state.mkdir(parents=True, exist_ok=True)
    user_home = mq_state / "home"
    user_home.mkdir(parents=True, exist_ok=True)
    store = (mq_state / "store").as_posix()

    namesrv_conf = mq_state / "namesrv.conf"
    namesrv_conf.write_text(
        f"listenPort={state['ports']['namesrv']}\n", encoding="utf-8"
    )
    broker_conf = mq_state / "broker.conf"
    broker_conf.write_text(
        "\n".join(
            [
                f"brokerClusterName=verify-order-hub-{run_id}",
                f"brokerName=verify-broker-{run_id}",
                "brokerId=0",
                f"namesrvAddr=127.0.0.1:{state['ports']['namesrv']}",
                "brokerIP1=127.0.0.1",
                f"listenPort={state['ports']['broker']}",
                f"storePathRootDir={store}",
                "autoCreateTopicEnable=true",
                "autoCreateSubscriptionGroup=true",
                "deleteWhen=04",
                "fileReservedTime=1",
                "flushDiskType=ASYNC_FLUSH",
                "brokerRole=ASYNC_MASTER",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["ROCKETMQ_HOME"] = str(home)
    env["JAVA_HOME"] = str(Path(java).parent.parent)

    logs = evidence_dir(run_id) / "launch" / "mq"
    logs.mkdir(parents=True, exist_ok=True)

    namesrv_cmd = rocketmq_java_cmd(
        home, java, user_home, "org.apache.rocketmq.namesrv.NamesrvStartup", ["-c", str(namesrv_conf)]
    )
    namesrv_pid = start_process(namesrv_cmd, logs / "namesrv-stdout.log", env=env)
    state["pids"]["namesrv"] = namesrv_pid
    save_state(run_id, state)
    print(f"[launch] RocketMQ namesrv pid={namesrv_pid} port={state['ports']['namesrv']}")
    if not wait_port(state["ports"]["namesrv"], timeout=timeout):
        raise RuntimeError(
            f"RocketMQ namesrv did not listen on {state['ports']['namesrv']}; see "
            f"{logs / 'namesrv-stdout.log'}"
        )
    namesrv_log = user_home / "logs" / "rocketmqlogs" / "namesrv.log"
    wait_log_pattern(namesrv_log, r"boot success|The Name Server boot success", timeout=30)

    broker_cmd = rocketmq_java_cmd(
        home, java, user_home, "org.apache.rocketmq.broker.BrokerStartup", ["-c", str(broker_conf)]
    )
    broker_pid = start_process(broker_cmd, logs / "broker-stdout.log", env=env)
    state["pids"]["broker"] = broker_pid
    save_state(run_id, state)
    print(f"[launch] RocketMQ broker pid={broker_pid} port={state['ports']['broker']}")
    if not wait_port(state["ports"]["broker"], timeout=timeout):
        raise RuntimeError(
            f"RocketMQ broker did not listen on {state['ports']['broker']}; see "
            f"{logs / 'broker-stdout.log'}"
        )
    broker_log = user_home / "logs" / "rocketmqlogs" / "broker.log"
    if not wait_log_pattern(broker_log, r"boot success", timeout=45):
        raise RuntimeError(f"RocketMQ broker never logged boot success; see {broker_log}")

    # Confirm the broker registered with the isolated nameserver. Registration
    # happens on a 10s heartbeat, so poll instead of trusting the port alone.
    cluster = None
    deadline = time.time() + 45
    while time.time() < deadline:
        cluster = mqadmin_cluster_list(home, java, state)
        if cluster.returncode == 0 and "verify-broker" in cluster.out:
            break
        time.sleep(5)
    if not cluster or cluster.returncode != 0 or "verify-broker" not in cluster.out:
        raise RuntimeError(
            "RocketMQ broker is not visible through the isolated nameserver after 45s:\n"
            + (cluster.out[-3000:] if cluster else "no output")
        )

    # A consumer cannot register until its topic route exists. Pre-create the
    # topic so the consumer heartbeat appears before the first order is placed.
    topic = f"order-events-topic-{run_id}"
    cluster_name = f"verify-order-hub-{run_id}"
    created = mqadmin_create_topic(home, java, state, topic, cluster_name)
    if created.returncode != 0:
        raise RuntimeError("failed to pre-create RocketMQ topic:\n" + created.out[-3000:])

    return {
        "enabled": True,
        "home": str(home),
        "namesrvPid": namesrv_pid,
        "brokerPid": broker_pid,
        "brokerLog": str(broker_log),
        "namesrvLog": str(namesrv_log),
        "cluster": cluster.out.strip()[-2000:],
        "topic": topic,
        "consumerGroup": f"order-service-event-consumer-{run_id}",
    }


def start_spring_service(run_id: str, state: dict, name: str, jar_rel: str, port: int, extra_args, java: str):
    jar = ROOT / jar_rel
    if not jar.is_file():
        raise RuntimeError(f"missing jar: {jar} (build first)")
    log = state_dir(run_id) / "logs" / f"{name}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    cmd = [java, "-jar", str(jar), f"--server.port={port}", *extra_args]
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    pid = start_process(cmd, log, env=env)
    print(f"[launch] {name} pid={pid} port={port} log={log}")
    return {"pid": pid, "log": str(log), "jar": str(jar), "cmd": cmd}


def wait_order_service(run_id: str, state: dict, log: Path, timeout=120) -> dict:
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        last = health(f"http://127.0.0.1:{state['ports']['order']}/actuator/health")
        if last.get("ok"):
            components = (last.get("json") or {}).get("components") or {}
            db_ok = components.get("db", {}).get("status") == "UP"
            if db_ok and wait_log_pattern(log, r"Started OrderServiceApplication", timeout=1):
                return {"health": last, "readiness": "health UP + db UP + Started log"}
        time.sleep(1.0)
    raise RuntimeError(
        f"order-service did not become ready within {timeout}s. Last health={last!r}. See {log}"
    )


def wait_consumer_registered(state: dict, timeout=60) -> dict:
    """Wait until the order-service consumer group is connected to the broker.

    A brand-new RocketMQ consumer group starts at CONSUME_FROM_LAST_OFFSET. If a
    message is sent before the group's first heartbeat, that event is skipped.
    Launch must therefore confirm the consumer heartbeat before a run starts.
    """
    group = state["mq"]["consumerGroup"]
    topic = state["mq"]["topic"]
    broker_log = Path(state["mq"]["brokerLog"])
    needle_group = f"new consumer connected, group: {group}"
    deadline = time.time() + timeout
    last_text = ""
    while time.time() < deadline:
        if broker_log.is_file():
            last_text = broker_log.read_text(encoding="utf-8", errors="replace")
            if needle_group in last_text and topic in last_text:
                return {
                    "ready": True,
                    "group": group,
                    "topic": topic,
                    "detail": "consumer heartbeat observed in broker.log",
                }
        time.sleep(1.0)
    return {
        "ready": False,
        "group": group,
        "topic": topic,
        "detail": f"no consumer heartbeat for group {group} within {timeout}s",
    }


def wait_pricing_service(run_id: str, state: dict, log: Path, timeout=120) -> dict:
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        last = health(f"http://127.0.0.1:{state['ports']['pricing']}/actuator/health")
        if last.get("ok"):
            components = (last.get("json") or {}).get("components") or {}
            db_ok = components.get("db", {}).get("status") == "UP"
            if db_ok and wait_log_pattern(log, r"Started PricingRiskApplication", timeout=1):
                return {"health": last, "readiness": "health UP + db UP + Started log"}
        time.sleep(1.0)
    raise RuntimeError(
        f"pricing-risk-service did not become ready within {timeout}s. Last health={last!r}. See {log}"
    )


def cmd_launch(args) -> int:
    requested = getattr(args, "launch_run_id", None) or getattr(args, "run_id", None)
    run_id = sanitize_run_id(
        requested or datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + os.urandom(2).hex()
    )
    old = read_current_run()
    if old and (state_dir(old) / "state.json").is_file():
        old_state = load_state(old)
        alive = [k for k, v in old_state.get("pids", {}).items() if pid_alive(v)]
        if alive:
            die(
                f"run {old} still has live processes {alive}. Run cleanup first or pass --run-id."
            )

    java = detect_java()
    major = java_major(java)
    if major and major < 17:
        die(f"Java 17+ required, found {major}")
    mvn_command()

    STATE_ROOT.mkdir(parents=True, exist_ok=True)
    evidence_dir(run_id).mkdir(parents=True, exist_ok=True)
    state_dir(run_id).mkdir(parents=True, exist_ok=True)
    write_current_run(run_id)

    commit = git(["rev-parse", "--short", "HEAD"])
    status_dirty = git(["status", "--porcelain"])
    state = {
        "runId": run_id,
        "phase": "launching",
        "startedAt": now_iso(),
        "root": str(ROOT),
        "commit": commit,
        "worktreeDirty": bool(status_dirty),
        "java": {"path": java, "major": major},
        "ports": {
            "order": args.order_port,
            "pricing": args.pricing_port,
            "namesrv": args.namesrv_port,
            "broker": args.broker_port,
        },
        "db": {
            "host": os.environ.get("MYSQL_HOST", "127.0.0.1"),
            "port": int(os.environ.get("MYSQL_PORT", "3306")),
            "name": f"order_hub_verify_{run_id}",
            "user": os.environ.get("MYSQL_USER", "root"),
            "password": os.environ.get("MYSQL_PASSWORD", "123456"),
            "createdByRun": False,
        },
        "mq": {"enabled": not args.no_mq},
        "pids": {},
        "jars": {},
        "defaultUser": "verify_buyer",
        "lastOrderNo": "",
        "lastSku": "",
    }
    save_state(run_id, state)

    try:
        print(f"[launch] run id: {run_id}")
        print(f"[launch] evidence: {evidence_dir(run_id)}")
        build_info = {"skipped": True} if args.skip_build else build_jars(run_id)

        for name, rel in (("order-service", DEFAULT_ORDER_JAR), ("pricing-risk-service", DEFAULT_PRICING_JAR)):
            jar = ROOT / rel
            if not jar.is_file():
                raise RuntimeError(f"missing jar {jar}; run without --skip-build")
            state["jars"][name] = {
                "path": rel,
                "sha256": sha256_file(jar),
                "size": jar.stat().st_size,
                "mtime": datetime.fromtimestamp(jar.stat().st_mtime).isoformat(timespec="seconds"),
            }
        state["build"] = build_info
        save_state(run_id, state)

        db_info = create_isolated_database(run_id, state)
        state["db"]["seedCheck"] = db_info["seedCheck"]
        save_state(run_id, state)

        mq_info = {"enabled": False, "reason": "disabled by --no-mq"}
        if state["mq"]["enabled"]:
            mq_info = launch_rocketmq(run_id, state, java, timeout=args.timeout)
            state["pids"]["namesrv"] = mq_info["namesrvPid"]
            state["pids"]["broker"] = mq_info["brokerPid"]
            state["mq"].update(
                {
                    "home": mq_info["home"],
                    "namesrvPid": mq_info["namesrvPid"],
                    "brokerPid": mq_info["brokerPid"],
                    "brokerLog": mq_info["brokerLog"],
                    "namesrvLog": mq_info["namesrvLog"],
                }
            )
            save_state(run_id, state)

        db = state["db"]
        jdbc = (
            f"jdbc:mysql://{db['host']}:{db['port']}/{db['name']}"
            "?useUnicode=true&characterEncoding=utf8&serverTimezone=Asia/Shanghai"
            "&allowPublicKeyRetrieval=true&useSSL=false"
        )

        pricing = start_spring_service(
            run_id,
            state,
            "pricing-risk-service",
            DEFAULT_PRICING_JAR,
            state["ports"]["pricing"],
            [
                "--spring.profiles.active=verify",
                "--spring.datasource.url=" + jdbc,
                "--spring.datasource.username=" + db["user"],
                "--spring.datasource.password=" + db["password"],
                "--spring.cloud.nacos.discovery.register-enabled=false",
            ],
            java,
        )
        state["pids"]["pricing"] = pricing["pid"]
        state["pricing"] = pricing
        save_state(run_id, state)
        pricing_ready = wait_pricing_service(run_id, state, Path(pricing["log"]), timeout=args.timeout)
        print(f"[launch] pricing-risk-service ready: {pricing_ready['readiness']}")

        topic = (
            mq_info.get("topic")
            if state["mq"]["enabled"]
            else f"order-events-topic-{run_id}"
        )
        consumer_group = (
            mq_info.get("consumerGroup")
            if state["mq"]["enabled"]
            else f"order-service-event-consumer-{run_id}"
        )
        order_args = [
            "--spring.profiles.active=verify",
            "--spring.datasource.url=" + jdbc,
            "--spring.datasource.username=" + db["user"],
            "--spring.datasource.password=" + db["password"],
            "--spring.cloud.nacos.discovery.register-enabled=false",
            "--order-hub.rules.max-quantity-per-order=20",
            "--order-hub.mq.order-event-topic=" + topic,
            "--order-hub.mq.consumer-group=" + consumer_group,
            "--order-hub.rpc.pricing-risk-url="
            + f"http://127.0.0.1:{state['ports']['pricing']}",
        ]
        if state["mq"]["enabled"]:
            order_args.append("--order-hub.mq.enabled=true")
            order_args.append(
                "--rocketmq.name-server=" + f"127.0.0.1:{state['ports']['namesrv']}"
            )
        else:
            order_args.append("--order-hub.mq.enabled=false")

        order = start_spring_service(
            run_id,
            state,
            "order-service",
            DEFAULT_ORDER_JAR,
            state["ports"]["order"],
            order_args,
            java,
        )
        state["pids"]["order"] = order["pid"]
        state["order"] = order
        state["mq"]["topic"] = topic
        state["mq"]["consumerGroup"] = consumer_group
        save_state(run_id, state)
        order_ready = wait_order_service(run_id, state, Path(order["log"]), timeout=args.timeout)
        print(f"[launch] order-service ready: {order_ready['readiness']}")

        consumer_ready = {"ready": True, "detail": "skipped: MQ disabled"}
        if state["mq"]["enabled"]:
            consumer_ready = wait_consumer_registered(state, timeout=60)
            if not consumer_ready["ready"]:
                raise RuntimeError(
                    "order-service RocketMQ consumer did not register before launch completed: "
                    + consumer_ready["detail"]
                )
            print(f"[launch] RocketMQ consumer ready: {consumer_ready['detail']}")
        state["mq"]["consumerReady"] = consumer_ready

        state["phase"] = "running"
        state["readyAt"] = now_iso()
        save_state(run_id, state)

        summary = {
            "runId": run_id,
            "startedAt": state["startedAt"],
            "readyAt": state["readyAt"],
            "commit": state["commit"],
            "worktreeDirty": state["worktreeDirty"],
            "ports": state["ports"],
            "database": {k: state["db"][k] for k in ("host", "port", "name", "user", "createdByRun")},
            "mq": {
                "enabled": state["mq"]["enabled"],
                "topic": state["mq"].get("topic"),
                "consumerGroup": state["mq"].get("consumerGroup"),
                "namesrv": f"127.0.0.1:{state['ports']['namesrv']}" if state["mq"]["enabled"] else None,
            },
            "pids": state["pids"],
            "jars": {k: {kk: vv for kk, vv in v.items() if kk != "sha256"} for k, v in state["jars"].items()},
            "build": state["build"],
            "readiness": {
                "order": order_ready,
                "pricing": pricing_ready,
                "mqConsumer": consumer_ready,
            },
            "evidence": str(evidence_dir(run_id)),
            "next": "Run `verify-ctl.py doctor`.",
        }
        write_json_artifact(run_id, "launch/launch.json", summary)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    except Exception as ex:
        eprint(f"[launch] FAILED: {ex}")
        try:
            cleanup_run(run_id, load_state(run_id), drop_db=True, keep_state=True, quiet=False)
        except Exception as cleanup_ex:
            eprint(f"[launch] cleanup after failure also failed: {cleanup_ex}")
        eprint(f"[launch] state kept at {state_dir(run_id)} for diagnosis; evidence at {evidence_dir(run_id)}")
        return 1


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------

def cmd_doctor(args) -> int:
    run_id = resolve_run_id(args)
    state = load_state(run_id)
    checks = []

    def add(name, ok, detail):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    add("phase", state.get("phase") == "running",
        f"phase={state.get('phase')}; cleanup has already run" if state.get("phase") != "running" else "running")

    current_commit = git(["rev-parse", "--short", "HEAD"])
    commit_ok = (
        (not current_commit and not state.get("commit"))
        or (bool(current_commit) and current_commit == state.get("commit"))
    )
    add("commit", commit_ok,
        f"launch={state.get('commit') or 'no-git'} current={current_commit or 'no-git'}")

    jar_checks = []
    for name, meta in state.get("jars", {}).items():
        path = ROOT / meta["path"]
        exists = path.is_file()
        same = exists and sha256_file(path) == meta["sha256"]
        jar_checks.append((name, exists, same))
    add("jars", all(exists and same for _, exists, same in jar_checks),
        "; ".join(f"{n}: exists={e}, hashMatch={s}" for n, e, s in jar_checks))

    source_dirs = [
        ROOT / "order-service" / "src" / "main",
        ROOT / "pricing-risk-service" / "src" / "main",
        ROOT / "order-common" / "src" / "main",
    ]
    newest_source = 0.0
    for d in source_dirs:
        if d.is_dir():
            for f in d.rglob("*"):
                if f.is_file():
                    newest_source = max(newest_source, f.stat().st_mtime)
    jar_mtime = 0.0
    for meta in state.get("jars", {}).values():
        p = ROOT / meta["path"]
        if p.is_file():
            jar_mtime = max(jar_mtime, p.stat().st_mtime)
    fresh = jar_mtime >= newest_source and jar_mtime > 0
    add("build-freshness", fresh,
        f"newestSource={datetime.fromtimestamp(newest_source).isoformat(timespec='seconds') if newest_source else 'n/a'} "
        f"jar={datetime.fromtimestamp(jar_mtime).isoformat(timespec='seconds') if jar_mtime else 'n/a'}")

    pid_checks = []
    expected = {
        "order": ["order-service-1.0.0-SNAPSHOT.jar", f"--server.port={state['ports']['order']}"],
        "pricing": ["pricing-risk-service-1.0.0-SNAPSHOT.jar", f"--server.port={state['ports']['pricing']}"],
    }
    if state.get("mq", {}).get("enabled"):
        expected["namesrv"] = ["NamesrvStartup"]
        expected["broker"] = ["BrokerStartup"]
    for name, needles in expected.items():
        pid = state.get("pids", {}).get(name)
        alive = pid_alive(pid or 0)
        cmdline = process_cmdline(pid) if alive else ""
        match = alive and all(n.lower() in cmdline.lower() for n in needles)
        pid_checks.append((name, pid, alive, match))
    add("pids", all(alive and match for _, _, alive, match in pid_checks),
        "; ".join(f"{n}: pid={p}, alive={a}, cmdMatch={m}" for n, p, a, m in pid_checks))

    port_checks = []
    for name in ("order", "pricing"):
        port = state["ports"][name]
        owner = port_owner(port)
        expected_pid = state["pids"].get(name)
        port_checks.append((name, port, owner, expected_pid, owner == expected_pid))
    if state.get("mq", {}).get("enabled"):
        for name in ("namesrv", "broker"):
            port = state["ports"][name]
            owner = port_owner(port)
            expected_pid = state["pids"].get(name)
            port_checks.append((name, port, owner, expected_pid, owner == expected_pid))
    add("ports", all(c[4] for c in port_checks),
        "; ".join(f"{n}:{p} owner={o} expected={e}" for n, p, o, e, _ in port_checks))

    order_health = health(f"http://127.0.0.1:{state['ports']['order']}/actuator/health")
    components = (order_health.get("json") or {}).get("components") or {}
    add("health-order", order_health.get("ok") and components.get("db", {}).get("status") == "UP",
        f"http={order_health.get('status')} body={(order_health.get('json') or {}).get('status')} "
        f"db={(components.get('db') or {}).get('status')}")

    pricing_health = health(f"http://127.0.0.1:{state['ports']['pricing']}/actuator/health")
    add("health-pricing", pricing_health.get("ok"),
        f"http={pricing_health.get('status')} body={(pricing_health.get('json') or {}).get('status')}")

    if state["db"].get("createdByRun"):
        seed = mysql_query_tsv(
            run_id,
            state,
            "SELECT (SELECT COUNT(*) FROM t_product) >= 4, "
            "(SELECT COUNT(*) FROM t_order) >= 2, "
            "(SELECT COUNT(*) FROM t_coupon) >= 3, "
            "(SELECT COUNT(*) FROM t_product WHERE sku='SKU-1001' AND status='ON_SALE') = 1;",
            database=state["db"]["name"],
        )
        add("database", seed.returncode == 0 and seed.out.strip() == "1\t1\t1\t1",
            f"products>=4, orders>=2, coupons>=3, SKU-1001 present = {seed.out.strip() or seed.out}; "
            f"exit={seed.returncode}")
    else:
        add("database", False, "database was not created by this run")

    if state.get("mq", {}).get("enabled"):
        home = detect_rocketmq_home()
        cluster_ok = False
        cluster_detail = "RocketMQ home not found"
        if home:
            cluster = mqadmin_cluster_list(Path(home), detect_java(), state)
            cluster_ok = cluster.returncode == 0 and "verify-broker" in cluster.out
            cluster_detail = (cluster.out.strip().splitlines()[-1] if cluster.out.strip() else "no output")
        add("mq", cluster_ok, cluster_detail)

        consumer = wait_consumer_registered(state, timeout=5)
        add("mq-consumer", consumer["ready"], consumer["detail"])
    else:
        add("mq", True, "skipped: MQ disabled for this run")
        add("mq-consumer", True, "skipped: MQ disabled for this run")

    auth = http_json(
        f"http://127.0.0.1:{state['ports']['order']}/api/v1/orders?page=1&size=1",
        headers=auth_headers("buyer-1"),
        timeout=10,
    )
    add("auth", auth["status"] == 200 and (auth.get("json") or {}).get("code") == "OK",
        f"GET /api/v1/orders as buyer-1 -> http={auth['status']} code={(auth.get('json') or {}).get('code')}")

    payload = {
        "runId": run_id,
        "checkedAt": now_iso(),
        "ok": all(c["ok"] for c in checks),
        "checks": checks,
    }
    write_json_artifact(run_id, "doctor.json", payload)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["ok"] else 1


# ---------------------------------------------------------------------------
# req / login / json-get
# ---------------------------------------------------------------------------

def substitute_tokens(run_id: str, state: dict, value: str) -> str:
    if value is None:
        return value
    value = value.replace("{run_id}", run_id)
    value = value.replace("{order_no}", state.get("lastOrderNo", ""))
    value = value.replace("{sku}", state.get("lastSku", ""))
    value = value.replace("{user}", state.get("defaultUser", "verify_buyer"))
    value = value.replace("{db}", state["db"]["name"])
    return value


def cmd_login(args) -> int:
    run_id = resolve_run_id(args)
    state = load_state(run_id)
    state["defaultUser"] = args.user
    save_state(run_id, state)
    payload = {
        "runId": run_id,
        "user": args.user,
        "authorization": f"Bearer demo-token-{args.user}",
        "note": "This demo authorizes any user id through the demo bearer prefix; login only records the default user for req.",
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def parse_field_value(raw: str):
    text = raw.strip()
    if text == "":
        return ""
    if text in ("null", "~"):
        return None
    if text.lower() == "true":
        return True
    if text.lower() == "false":
        return False
    if text.startswith("{") or text.startswith("["):
        try:
            return json.loads(text)
        except Exception:
            pass
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if re.fullmatch(r"-?\d+\.\d+", text):
        return float(text)
    return raw


def cmd_req(args) -> int:
    run_id = resolve_run_id(args)
    state = load_state(run_id)

    service = args.service
    base = (
        f"http://127.0.0.1:{state['ports']['pricing']}"
        if service == "pricing"
        else f"http://127.0.0.1:{state['ports']['order']}"
    )
    path = substitute_tokens(run_id, state, args.path)
    if not path.startswith("/"):
        path = "/" + path
    url = base + path

    if args.body and args.field:
        die("use either a positional JSON body or --field values, not both")
    parsed_body = None
    if args.field:
        parsed_body = {}
        for raw in args.field:
            if "=" not in raw:
                die(f"--field must be NAME=VALUE, got {raw!r}")
            key, value = raw.split("=", 1)
            parsed_body[key.strip()] = parse_field_value(substitute_tokens(run_id, state, value))
    elif args.body:
        body_text = substitute_tokens(run_id, state, args.body)
        try:
            parsed_body = json.loads(body_text)
        except Exception:
            die("request body is not valid JSON; use --field name=value to avoid shell quoting issues")

    user = args.user or state.get("defaultUser", "verify_buyer")
    headers = {}
    if not args.no_auth and service == "order":
        headers.update(auth_headers(substitute_tokens(run_id, state, user)))
    for raw in args.header or []:
        if ":" not in raw:
            die(f"header must be 'Name: value', got {raw!r}")
        key, value = raw.split(":", 1)
        headers[key.strip()] = substitute_tokens(run_id, state, value.strip())

    started = now_iso()
    try:
        response = http_json(url, method=args.method.upper(), body=parsed_body, headers=headers,
                             timeout=args.timeout)
    except Exception as ex:
        payload = {
            "runId": run_id,
            "timestamp": started,
            "request": {
                "method": args.method.upper(),
                "url": url,
                "headers": redact_headers(headers),
                "body": parsed_body,
            },
            "error": str(ex),
        }
        if args.save:
            write_json_artifact(run_id, args.save, payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1

    body_json = response.get("json")
    captured = {}
    if isinstance(body_json, dict):
        data = body_json.get("data")
        if isinstance(data, dict):
            if args.method.upper() == "POST" and re.fullmatch(r"/api/v1/orders/?", path):
                if data.get("orderNo"):
                    state["lastOrderNo"] = data["orderNo"]
                    captured["orderNo"] = data["orderNo"]
            if args.method.upper() == "POST" and re.fullmatch(r"/api/v1/products/?", path):
                if data.get("sku"):
                    state["lastSku"] = data["sku"]
                    captured["sku"] = data["sku"]
        if captured:
            save_state(run_id, state)

    assertion = None
    if args.expect_status is not None:
        assertion = {
            "expectStatus": args.expect_status,
            "actualStatus": response["status"],
            "passed": response["status"] == args.expect_status,
        }

    payload = {
        "runId": run_id,
        "timestamp": started,
        "request": {
            "method": args.method.upper(),
            "url": url,
            "headers": redact_headers(headers),
            "body": parsed_body,
        },
        "response": {
            "status": response["status"],
            "headers": redact_headers(response.get("headers", {})),
            "body": body_json if body_json is not None else response["text"],
            "elapsedMs": response["elapsedMs"],
        },
        "captured": captured,
        "assertion": assertion,
    }
    if args.save:
        write_json_artifact(run_id, args.save, payload)

    print(f"HTTP {response['status']} {args.method.upper()} {url} ({response['elapsedMs']}ms)")
    print(json.dumps(body_json, ensure_ascii=False, indent=2) if body_json is not None else response["text"])
    if captured:
        print("captured:", json.dumps(captured, ensure_ascii=False))
    if assertion and not assertion["passed"]:
        eprint(f"ASSERTION FAILED: expected HTTP {args.expect_status}, got {response['status']}")
        return 1
    return 0


def cmd_json_get(args) -> int:
    run_id = resolve_run_id(args)
    path = Path(args.file)
    if not path.is_absolute():
        path = resolve_evidence_path(run_id, args.file)
    if not path.is_file():
        die(f"file not found: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    value = payload
    for part in args.path.split("."):
        if part == "":
            continue
        if isinstance(value, list):
            value = value[int(part)]
        elif isinstance(value, dict):
            if part not in value:
                die(f"path {args.path!r} not found in {path}")
            value = value[part]
        else:
            die(f"cannot descend into {type(value).__name__} at {part!r}")
    if isinstance(value, (dict, list)):
        print(json.dumps(value, ensure_ascii=False, indent=2))
    else:
        print(value)
    return 0


# ---------------------------------------------------------------------------
# event polling / db-query / logs
# ---------------------------------------------------------------------------

def cmd_wait_event(args) -> int:
    run_id = resolve_run_id(args)
    state = load_state(run_id)
    order_no = args.order_no or state.get("lastOrderNo", "")
    if not order_no:
        die("no order number: pass --order-no or create an order in this run first")
    user = args.user or state.get("defaultUser", "verify_buyer")
    url = (
        f"http://127.0.0.1:{state['ports']['order']}/api/v1/orders/"
        f"{order_no}/events"
    )
    deadline = time.time() + args.timeout
    last = None
    matched = []
    while time.time() < deadline:
        last = http_json(url, headers=auth_headers(user), timeout=10)
        events = ((last.get("json") or {}).get("data") or [])
        matched = [
            e for e in events
            if not args.event_type or e.get("eventType") == args.event_type
        ]
        if matched:
            break
        time.sleep(args.interval)
    payload = {
        "runId": run_id,
        "checkedAt": now_iso(),
        "orderNo": order_no,
        "expectedEventType": args.event_type,
        "found": bool(matched),
        "matchedEvents": matched,
        "response": {
            "status": (last or {}).get("status"),
            "body": (last or {}).get("json"),
        },
    }
    if args.save:
        write_json_artifact(run_id, args.save, payload)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if not matched:
        eprint(
            f"EVENT WAIT TIMED OUT after {args.timeout}s: no "
            f"{args.event_type or 'any'} event for order {order_no}"
        )
        return 1
    return 0


def cmd_db_query(args) -> int:
    run_id = resolve_run_id(args)
    state = load_state(run_id)
    sql = substitute_tokens(run_id, state, args.sql)
    if args.format == "tsv":
        proc = mysql_query_tsv(run_id, state, sql, database=state["db"]["name"])
    else:
        proc = mysql_query_table(run_id, state, sql, database=state["db"]["name"])
    text = proc.out
    if args.save:
        write_text_artifact(run_id, args.save, text + f"\n[exit={proc.returncode}]\n")
    print(text)
    return 0 if proc.returncode == 0 else 1


def log_path_for(run_id: str, state: dict, app: str) -> Path:
    if app == "order":
        return Path(state["order"]["log"])
    if app == "pricing":
        return Path(state["pricing"]["log"])
    if app in ("broker", "namesrv"):
        if not state.get("mq", {}).get("enabled"):
            die("MQ is disabled for this run")
        key = "brokerLog" if app == "broker" else "namesrvLog"
        return Path(state["mq"][key])
    die(f"unknown app {app!r}")


def cmd_logs(args) -> int:
    run_id = resolve_run_id(args)
    state = load_state(run_id)
    path = log_path_for(run_id, state, args.app)
    if not path.is_file():
        die(f"log file not found: {path}")
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if args.grep:
        regex = re.compile(args.grep)
        lines = [line for line in lines if regex.search(line)]
    if args.tail:
        lines = lines[-args.tail:]
    text = "\n".join(lines) + ("\n" if lines else "")
    if args.save:
        write_text_artifact(run_id, args.save, text)
    print(text)
    if args.check_clean:
        bad = [line for line in lines if re.search(r"\bERROR\b|Exception|Caused by:", line)]
        if bad:
            eprint(f"CLEAN CHECK FAILED: {len(bad)} error-like line(s) in {path}")
            return 1
        print(f"CLEAN: no ERROR/Exception lines in the selected slice of {path}")
    return 0


# ---------------------------------------------------------------------------
# cleanup
# ---------------------------------------------------------------------------

def cleanup_run(run_id: str, state: dict, drop_db: bool, keep_state: bool, quiet=False) -> dict:
    results = []
    expected = {
        "order": ["order-service-1.0.0-SNAPSHOT.jar"],
        "pricing": ["pricing-risk-service-1.0.0-SNAPSHOT.jar"],
        "broker": ["BrokerStartup"],
        "namesrv": ["NamesrvStartup"],
    }
    for name in ("order", "pricing", "broker", "namesrv"):
        pid = state.get("pids", {}).get(name)
        if not pid:
            continue
        results.append(stop_pid(pid, name, expected.get(name, [])))

    ports_closed = {}
    port_names = ["order", "pricing"]
    if state.get("mq", {}).get("enabled"):
        port_names.extend(["broker", "namesrv"])
    for name in port_names:
        port = state.get("ports", {}).get(name)
        if port:
            ports_closed[name] = wait_port_closed(port, timeout=20)

    db_result = {"dropped": False, "detail": "not created by this run"}
    db_name = state.get("db", {}).get("name", "")
    if drop_db and state.get("db", {}).get("createdByRun"):
        if not re.fullmatch(r"order_hub_verify_[A-Za-z0-9_]+", db_name):
            db_result = {"dropped": False, "detail": f"refusing to drop unexpected database {db_name!r}"}
        else:
            proc = mysql_run(run_id, state, f"DROP DATABASE IF EXISTS `{db_name}`;")
            db_result = {
                "dropped": proc.returncode == 0,
                "detail": proc.out.strip() or f"exit={proc.returncode}",
                "database": db_name,
            }

    summary = {
        "runId": run_id,
        "cleanedAt": now_iso(),
        "processes": results,
        "portsClosed": ports_closed,
        "database": db_result,
        "stateKept": keep_state,
        "evidencePreserved": str(evidence_dir(run_id)),
    }
    if not quiet:
        print(json.dumps(summary, ensure_ascii=False, indent=2))

    # Always write cleanup proof before deleting scratch state.
    write_json_artifact(run_id, "cleanup.json", summary)

    processes_ok = all(r["stopped"] for r in results)
    ports_ok = all(ports_closed.values())
    db_ok = (not drop_db) or (not state.get("db", {}).get("createdByRun")) or db_result.get("dropped")
    if processes_ok and ports_ok and db_ok:
        if not keep_state:
            if read_current_run() == run_id:
                current_run_file().unlink(missing_ok=True)
            shutil.rmtree(state_dir(run_id), ignore_errors=True)
    return summary


def cmd_cleanup(args) -> int:
    run_id = resolve_run_id(args)
    state = load_state(run_id)
    summary = cleanup_run(
        run_id, state, drop_db=not args.keep_db, keep_state=args.keep_state, quiet=False
    )
    processes_ok = all(r["stopped"] for r in summary["processes"])
    ports_ok = all(summary["portsClosed"].values())
    db_ok = (args.keep_db) or (not state.get("db", {}).get("createdByRun")) or summary["database"].get("dropped")
    ok = processes_ok and ports_ok and db_ok
    if ok:
        print(f"cleanup OK. Evidence kept at {evidence_dir(run_id)}")
        return 0
    eprint("cleanup INCOMPLETE; inspect cleanup.json and the remaining PIDs/ports above")
    return 1


# ---------------------------------------------------------------------------
# misc commands
# ---------------------------------------------------------------------------

def cmd_run_id(args) -> int:
    print(read_current_run())
    return 0


def cmd_status(args) -> int:
    run_id = resolve_run_id(args)
    state = load_state(run_id)
    pids = {name: {"pid": pid, "alive": pid_alive(pid)} for name, pid in state.get("pids", {}).items()}
    print(json.dumps({
        "runId": run_id,
        "phase": state.get("phase"),
        "startedAt": state.get("startedAt"),
        "readyAt": state.get("readyAt"),
        "pids": pids,
        "ports": state.get("ports"),
        "database": state["db"]["name"],
        "mqEnabled": state.get("mq", {}).get("enabled"),
        "evidence": str(evidence_dir(run_id)),
    }, ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------------------
# argparse
# ---------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        description="Isolated end-to-end verification control for the Order Hub demo."
    )
    parser.add_argument("--run-id", help="verification run id (default: current run)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("launch", help="build, start isolated MySQL schema + RocketMQ + both services")
    p.add_argument("--run-id", dest="launch_run_id")
    p.add_argument("--skip-build", action="store_true")
    p.add_argument("--no-mq", action="store_true", help="launch without RocketMQ / order-events feature")
    p.add_argument("--order-port", type=int, default=ORDER_PORT_DEFAULT)
    p.add_argument("--pricing-port", type=int, default=PRICING_PORT_DEFAULT)
    p.add_argument("--namesrv-port", type=int, default=NAMESRV_PORT_DEFAULT)
    p.add_argument("--broker-port", type=int, default=BROKER_PORT_DEFAULT)
    p.add_argument("--timeout", type=int, default=120)
    p.set_defaults(func=cmd_launch)

    p = sub.add_parser("doctor", help="read-only readiness and isolation checks")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("login", help="set the default demo user for req")
    p.add_argument("user")
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("req", help="send an HTTP request and capture a transcript")
    p.add_argument("--user", help="demo user id (default: last login, else verify_buyer)")
    p.add_argument("--service", choices=["order", "pricing"], default="order")
    p.add_argument("--no-auth", action="store_true")
    p.add_argument("--header", "-H", action="append", default=[])
    p.add_argument("--save", help="evidence path (relative to .verify-evidence/<run>/ unless absolute)")
    p.add_argument("--expect-status", type=int)
    p.add_argument("--timeout", type=float, default=20)
    p.add_argument("--field", "-F", action="append", default=[],
                   help="JSON body field as NAME=VALUE; repeat for multiple fields (shell-safe)")
    p.add_argument("method")
    p.add_argument("path")
    p.add_argument("body", nargs="?")
    p.set_defaults(func=cmd_req)

    p = sub.add_parser("wait-event", help="poll the order event audit API until an event appears")
    p.add_argument("--order-no", help="order number (default: last order created in this run)")
    p.add_argument("--event-type", help="ORDER_CREATED, ORDER_PAID, ORDER_CANCELLED")
    p.add_argument("--user", help="demo user id")
    p.add_argument("--timeout", type=float, default=20)
    p.add_argument("--interval", type=float, default=1.0)
    p.add_argument("--save")
    p.set_defaults(func=cmd_wait_event)

    p = sub.add_parser("db-query", help="read-only SQL against the run database")
    p.add_argument("sql")
    p.add_argument("--save")
    p.add_argument("--format", choices=["table", "tsv"], default="table")
    p.set_defaults(func=cmd_db_query)

    p = sub.add_parser("logs", help="read a service or RocketMQ log slice")
    p.add_argument("--app", choices=["order", "pricing", "broker", "namesrv"], required=True)
    p.add_argument("--tail", type=int, default=200)
    p.add_argument("--grep")
    p.add_argument("--check-clean", action="store_true")
    p.add_argument("--save")
    p.set_defaults(func=cmd_logs)

    p = sub.add_parser("json-get", help="read a dotted path from a captured JSON file")
    p.add_argument("file")
    p.add_argument("path")
    p.set_defaults(func=cmd_json_get)

    p = sub.add_parser("run-id", help="print the current run id")
    p.set_defaults(func=cmd_run_id)

    p = sub.add_parser("status", help="show recorded process/port state")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("cleanup", help="stop only this run's PIDs, drop its schema, keep evidence")
    p.add_argument("--keep-db", action="store_true")
    p.add_argument("--keep-state", action="store_true")
    p.set_defaults(func=cmd_cleanup)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return args.func(args)
    except KeyboardInterrupt:
        eprint("interrupted")
        return 130


if __name__ == "__main__":
    sys.exit(main())
