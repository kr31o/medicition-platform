#!/usr/bin/env python3
"""يشغّل المنصة محليًا: API وعامل خلفية لكل خدمة، والواجهة. [إضافة]

    python scripts/dev.py up                 # كل الخدمات والواجهة
    python scripts/dev.py up auth order      # خدمات محددة (web = الواجهة)
    python scripts/dev.py status             # حالة /ready لكل خدمة
    python scripts/dev.py down               # إيقاف الكل
    python scripts/dev.py restart            # إيقاف ثم تشغيل (بعد تعديل .env)

لكل خدمة عمليتان من ملف واحد: `main.py api` (الـ API، وفيها استقبال الأحداث) و`main.py worker`
(توصيل أحداث الـ outbox والمهام الدورية)، عدا notification: لا عامل لها لأنها لا تنشر أحداثًا.
والواجهة عملية أخرى: scripts/web.py على المنفذ 5173.
السجلات في var/log/ والـ PIDs في var/run/. يعمل على Windows و macOS و Linux.
"""

from __future__ import annotations

import argparse
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / "var" / "log"
RUN_DIR = ROOT / "var" / "run"

# الخدمات الست ومنافذها الافتراضية (كما في medplat.config.DEFAULT_PORTS).
_DEFAULT_PORTS = [
    ("auth", 5001),
    ("pharmacy", 5003),
    ("medication", 5004),
    ("order", 5006),
    ("health", 5007),
    ("notification", 5009),
]


def _env_ports() -> list[tuple[str, int]]:
    """المنافذ من .env (<NAME>_SERVICE_PORT) كما تقرؤها الخدمات نفسها، لا أرقام ثابتة."""
    try:
        from dotenv import dotenv_values

        env = {**dotenv_values(ROOT / ".env"), **os.environ}
    except ImportError:  # قبل تثبيت الاعتماديات
        env = dict(os.environ)
    ports = []
    for name, default in _DEFAULT_PORTS:
        raw = (env.get(f"{name.upper()}_SERVICE_PORT") or "").strip()
        ports.append((name, int(raw) if raw.isdigit() else default))
    return ports


SERVICES = _env_ports()


def _web_port() -> int:
    """منفذ الواجهة (scripts/web.py): WEB_PORT في .env، والافتراضي 5173."""
    try:
        from dotenv import dotenv_values

        raw = ({**dotenv_values(ROOT / ".env"), **os.environ}.get("WEB_PORT") or "").strip()
    except ImportError:
        raw = (os.environ.get("WEB_PORT") or "").strip()
    return int(raw) if raw.isdigit() else 5173


WEB_PORT = _web_port()


# ملف تشغيل كل خدمة: «main.py api» للـ API و«main.py worker» للعامل.
ENTRY = "main.py"
# خدمات بلا عامل: notification لا تنشر أحداثًا ولا مهام دورية لها.
NO_WORKER = {"notification"}


def _service_dir(name: str) -> Path:
    return ROOT / "services" / f"{name}-service"


def _pid_file(name: str, role: str) -> Path:
    return RUN_DIR / f"{name}-{role}.pid"


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        result = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True)
        return str(pid) in result.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _start_marker(pid: int) -> str | None:
    """بصمة بدء العملية: PID يُعاد استعماله بعد إعادة تشغيل الجهاز، وبصمة البدء لا.

    بدونها كان ملف PID قديم يشير إلى برنامج آخر حمل نفس الرقم: `up` يظنه خدمتنا
    فلا يشغّلها، و`down` يرسل إليه إشارة الإيقاف (وعلى Windows يقتله مع شجرته).
    """
    try:
        if sys.platform.startswith("linux"):
            stat = Path(f"/proc/{pid}/stat").read_text()
            return stat.rsplit(")", 1)[1].split()[19]  # الحقل 22: وقت البدء منذ الإقلاع
        if sys.platform == "win32":
            result = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CreationDate.ToString('o')"],
                capture_output=True, text=True, timeout=10,
            )
        else:  # macOS وغيرها
            result = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=10)
        marker = result.stdout.strip()
        return marker or None
    except (OSError, IndexError, subprocess.SubprocessError):
        return None


def _read_pid(path: Path) -> int | None:
    try:
        lines = path.read_text().splitlines()
        pid = int(lines[0].strip())
    except (OSError, ValueError, IndexError):
        return None
    if not _alive(pid):
        return None
    recorded = lines[1].strip() if len(lines) > 1 else ""
    if recorded and _start_marker(pid) != recorded:
        return None  # الرقم صار لعملية أخرى: الملف قديم، لا نلمسها
    return pid


def _port_busy(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _port_owner(port: int) -> str:
    """اسم ورقم العملية التي تستمع على المنفذ، إن أمكن معرفتها — للرسالة فقط."""
    try:
        if sys.platform == "win32":
            listing = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=10).stdout
            for line in listing.splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[1].endswith(f":{port}") and parts[3].upper() == "LISTENING":
                    pid = parts[4]
                    task = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                                          capture_output=True, text=True, timeout=10).stdout.strip()
                    name = task.split(",")[0].strip('"') if task.startswith('"') else "?"
                    return f"{name} (PID {pid})"
        else:
            out = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpc"],
                                 capture_output=True, text=True, timeout=10).stdout
            fields = {line[0]: line[1:] for line in out.splitlines() if line}
            if "p" in fields:
                return f"{fields.get('c', '?')} (PID {fields['p']})"
    except (OSError, subprocess.SubprocessError, IndexError):
        pass
    return ""


FOREIGN_HELP = """
منافذ تستعملها عمليات ليست من هذه النسخة. السبب المعتاد: نسخة أخرى من المشروع
(مجلد آخر) ما زالت خدماتها تعمل في الخلفية. أوقفها ثم أعد المحاولة:
  - من مجلد تلك النسخة:   python scripts/dev.py down
  - أو على Windows:        taskkill /F /IM python.exe     (يغلق كل برامج Python العاملة)
  - أو على macOS/Linux:    kill <PID> للأرقام المذكورة أعلاه
  - أو أعد تشغيل الجهاز.
"""


def _spawn(command: list[str], cwd: Path, pid_file: Path, log_name: str) -> int:
    """يشغّل عملية في الخلفية، سجلها في var/log/<log_name> ورقمها في pid_file."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    log = open(LOG_DIR / log_name, "a", encoding="utf-8")
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONPATH": str(ROOT / "packages" / "platform")}
    kwargs: dict = {}
    if sys.platform == "win32":
        # مجموعة عمليات جديدة: Ctrl+C في الطرفية لا يصل إلى الخدمات.
        # وبلا نافذة: الخدمة لا ترتبط بطرفية dev.py. Windows يُنهي كل عملية مرتبطة
        # بطرفية عند إغلاق نافذتها، فكانت الخدمات تتوقف كلها بإغلاق الطرفية.
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        **kwargs,
    )
    pid_file.write_text(f"{process.pid}\n{_start_marker(process.pid) or ''}\n")
    return process.pid


def _port_taken(label: str, port: int) -> bool:
    """عملية أخرى (نسخة سابقة فقدت ملف PID، أو برنامج آخر) تخدم المنفذ: لو تجاهلناها
    لقال /ready "جاهز" عن خدمة ليست خدمتنا."""
    if not _port_busy(port):
        return False
    owner = _port_owner(port)
    print(f"  {label} ✗ المنفذ {port} مستخدم من عملية أخرى" + (f": {owner}" if owner else "") + " — أوقفها أولًا")
    return True


def _start(name: str, role: str, port: int) -> bool:
    label = f"{name:<13} {role:<6}"
    if _read_pid(_pid_file(name, role)):
        print(f"  {label} يعمل مسبقًا")
        return True
    if role == "api" and _port_taken(label, port):
        return False
    pid = _spawn([sys.executable, ENTRY, role], _service_dir(name), _pid_file(name, role), f"{name}-{role}.log")
    print(f"  {label} pid {pid}")
    return True


WEB_PID = RUN_DIR / "web.pid"
WEB_LABEL = f"{'web':<13} {'':<6}"


def _start_web() -> None:
    if _read_pid(WEB_PID):
        print(f"  {WEB_LABEL} يعمل مسبقًا")
    elif not _port_taken(WEB_LABEL, WEB_PORT):
        pid = _spawn([sys.executable, str(ROOT / "scripts" / "web.py")], ROOT, WEB_PID, "web.log")
        print(f"  {WEB_LABEL} pid {pid}")


def _stop(pid_file: Path, label: str) -> int | None:
    """يرسل إشارة الإيقاف ويرجع الـ PID؛ الانتظار في _wait_all لكل العمليات معًا."""
    pid = _read_pid(pid_file)
    if pid:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            try:
                os.killpg(pid, signal.SIGTERM)
            except OSError:
                os.kill(pid, signal.SIGTERM)
        print(f"  {label} أُوقف")
    pid_file.unlink(missing_ok=True)
    return pid


def _wait_all(pids: list[int], timeout: float = 15.0) -> None:
    """ننتظر خروج العمليات فعلًا: restart يشغّل النسخ الجديدة فورًا، والمنافذ
    يجب أن تكون قد تحررت، وإلا رُفض التشغيل لأنها "مستخدمة من عملية أخرى"."""
    deadline = time.time() + timeout
    while any(_alive(pid) for pid in pids) and time.time() < deadline:
        time.sleep(0.2)
    for pid in pids:
        if _alive(pid) and sys.platform != "win32":
            os.kill(pid, signal.SIGKILL)


def _ready(port: int) -> str:
    try:
        with urlopen(f"http://127.0.0.1:{port}/ready", timeout=2) as response:
            return "ready" if response.status == 200 else "degraded"
    except URLError as exc:
        reason = getattr(exc, "reason", None)
        if getattr(exc, "code", None) == 503:
            return "degraded"
        return "down" if reason else "degraded"
    except Exception:
        return "down"


_DEPENDENCY_HINT = {
    "database": "MySQL لا يرد — هل خدمة MySQL تعمل؟ وهل نُفّذ python scripts/setup.py؟",
    "jwt_public_key": "مفتاح JWT غير موجود — نفّذ python scripts/setup.py",
    "jwt_keys": "مفاتيح JWT غير موجودة — نفّذ python scripts/setup.py",
}


def _degraded_reason(port: int) -> str:
    """أي اعتمادية أبلغت عنها /ready (الرد 503 يحمل أسماءها)."""
    import json

    try:
        with urlopen(f"http://127.0.0.1:{port}/ready", timeout=2) as response:
            body = response.read()
    except URLError as exc:
        body = exc.read() if hasattr(exc, "read") else b""
    except Exception:
        return ""
    try:
        data = json.loads(body or b"{}")
    except ValueError:
        return ""
    checks = data.get("checks") if isinstance(data.get("checks"), dict) else data
    failing = [k for k, v in checks.items() if k not in ("status", "service") and v != "ok"]
    return "؛ ".join(_DEPENDENCY_HINT.get(k, k) for k in failing)


def _selected(names: list[str]) -> tuple[list[tuple[str, int]], bool]:
    """(الخدمات المطلوبة، هل الواجهة معها). بلا أسماء: كل الخدمات والواجهة."""
    if not names:
        return SERVICES, True
    unknown = set(names) - {n for n, _ in SERVICES} - {"web"}
    if unknown:
        sys.exit(f"خدمات غير معروفة: {', '.join(sorted(unknown))}")
    return [(n, p) for n, p in SERVICES if n in names], "web" in names


def _down(selected: list[tuple[str, int]], web: bool) -> None:
    print("إيقاف:")
    pids = [_stop(WEB_PID, WEB_LABEL)] if web else []
    for name, _ in selected:
        pids += [_stop(_pid_file(name, "worker"), f"{name:<13} {'worker':<6}"), _stop(_pid_file(name, "api"), f"{name:<13} {'api':<6}")]
    _wait_all([pid for pid in pids if pid])


def _up(selected: list[tuple[str, int]], web: bool) -> None:
    print("تشغيل:")
    for name, port in selected:
        if _start(name, "api", port) and name not in NO_WORKER:
            _start(name, "worker", port)
    if web:
        _start_web()
    # ننتظر حتى تجهز كل خدمة والواجهة (أو 30 ثانية) قبل طباعة الحالة.
    deadline = time.time() + 30
    pending = {name: (lambda port=port: _ready(port) == "ready") for name, port in selected}
    if web:
        pending["web"] = lambda: _web_state()[0] == "ready"
    while pending and time.time() < deadline:
        for name, ready in list(pending.items()):
            if ready():
                pending.pop(name)
        time.sleep(0.5)


def _service_state(name: str, port: int) -> tuple[str, str]:
    """(الحالة، ملاحظة) لخدمة: ready أو degraded أو down أو foreign."""
    state = _ready(port)
    if not _read_pid(_pid_file(name, "api")) and (state != "down" or _port_busy(port)):
        # المنفذ تخدمه عملية لم يشغّلها dev.py (نسخة أخرى من المشروع، أو برنامج آخر).
        return "foreign", "  المنفذ تخدمه عملية ليست من dev.py"
    if state == "ready" and name not in NO_WORKER and not _read_pid(_pid_file(name, "worker")):
        # الـ API لا تحتاج العامل لتعمل، لكن بدونه لا تُوصَّل الأحداث.
        return "degraded", "  العامل (worker) متوقف: الأحداث تنتظر في الـ outbox"
    if state == "degraded":
        reason = _degraded_reason(port)
        return state, f"  {reason}" if reason else ""
    return state, ""


def _web_state() -> tuple[str, str]:
    """(الحالة، ملاحظة) للواجهة: ready إن ردت /config.json."""
    if not _read_pid(WEB_PID):
        return ("foreign", "  المنفذ تخدمه عملية ليست من dev.py") if _port_busy(WEB_PORT) else ("down", "")
    try:
        with urlopen(f"http://127.0.0.1:{WEB_PORT}/config.json", timeout=2) as response:
            if response.status == 200:
                return "ready", f"  افتح http://127.0.0.1:{WEB_PORT}"
    except Exception:  # noqa: BLE001
        pass
    return "down", f"  السجل في {LOG_DIR / 'web.log'}"


def _status(selected: list[tuple[str, int]], web: bool) -> int:
    print("الحالة:")
    failures = foreign = 0
    rows = [(name, port, *_service_state(name, port)) for name, port in selected]
    if web:
        rows.append(("web", WEB_PORT, *_web_state()))
    for name, port, state, note in rows:
        failures += state != "ready"
        foreign += state == "foreign"
        mark = {"ready": "✓", "degraded": "!", "down": "✗", "foreign": "✗"}[state]
        print(f"  {mark} {name:<13} :{port}  {state}{note}")
    if failures:
        print(f"\nخدمات غير جاهزة: {failures}. السجلات في {LOG_DIR}")
        if foreign:
            print(FOREIGN_HELP)
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["up", "down", "status", "restart"])
    parser.add_argument("services", nargs="*")
    args = parser.parse_args()
    selected, web = _selected(args.services)

    if args.command in {"down", "restart"}:
        _down(selected, web)
    if args.command in {"up", "restart"}:
        _up(selected, web)
    if args.command in {"up", "restart", "status"}:
        return _status(selected, web)
    return 0


if __name__ == "__main__":
    sys.exit(main())
