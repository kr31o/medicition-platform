import logging
import multiprocessing
import os
import signal
import socket
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

BACKEND = Path(__file__).resolve().parent
sys.path.insert(0, str(BACKEND / "shared"))

from medplat.config import SERVICE_NAMES, env_int, env_str, service_port

CONTEXT = multiprocessing.get_context("spawn")
LOCAL = build_opener(ProxyHandler({}))


def check_available_ports():
    ports = {name: service_port(name) for name in SERVICE_NAMES}
    ports["web"] = env_int("WEB_PORT", 5173, minimum=1, maximum=65535)
    if len(set(ports.values())) != len(ports):
        raise RuntimeError("خصّص منفذًا مختلفًا لكل خدمة في .env.")
    for name, port in ports.items():
        with socket.socket() as test:
            test.settimeout(0.3)
            if test.connect_ex(("127.0.0.1", port)) == 0:
                raise RuntimeError(f"منفذ {name} مشغول ({port}). أوقف النسخة الأخرى أولًا.")
    return ports


def prepare_process(name):
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    sys.path.insert(0, str(BACKEND / name))


def run_worker(name, stop, loaded, services_ready):
    prepare_process(name)
    from background import run

    loaded.set()
    services_ready.wait()
    if not stop.is_set():
        run(stop)


def run_server(name, port, stop):
    prepare_process(name)

    if name == "web":
        from backend.gateway import Gateway, Server
        server = Server(("127.0.0.1", port), Gateway)
    else:
        from app import create_app
        from werkzeug.serving import make_server
        logging.getLogger("werkzeug").setLevel(logging.WARNING)
        host = env_str(f"{name.upper()}_SERVICE_HOST", "127.0.0.1")
        server = make_server(host, port, create_app(), threaded=True)

    with server:
        server.timeout = 0.3
        while not stop.is_set():
            server.handle_request()


def check_processes(processes):
    for process in processes:
        if process.exitcode is not None:
            raise RuntimeError(f"توقفت عملية {process.name}. راجع الخطأ الظاهر في الطرفية.")


def wait_until_ready(ports, processes, workers):
    pending = dict(ports)
    deadline = time.monotonic() + 60
    while True:
        check_processes(processes)
        for name, port in list(pending.items()):
            path = "config.json" if name == "web" else "ready"
            try:
                with LOCAL.open(f"http://127.0.0.1:{port}/{path}", timeout=2):
                    del pending[name]
            except OSError:
                continue
        waiting = list(pending) + [name for name, loaded in workers.items() if not loaded.is_set()]
        if not waiting:
            return
        if time.monotonic() > deadline:
            raise RuntimeError(f"تعذّر تشغيل {', '.join(waiting)}. تحقق من MySQL والمفاتيح.")
        time.sleep(0.25)


def start_process(processes, name, target, *args):
    child = CONTEXT.Process(name=name, target=target, args=args, daemon=True)
    child.start()
    processes.append(child)


def start_services(ports, processes, stop):
    for name, port in ports.items():
        start_process(processes, f"{name}-api", run_server, name, port, stop)


def start_workers(processes, stop, services_ready):
    workers = {}
    for name in SERVICE_NAMES:
        if (BACKEND / name / "background.py").is_file():
            label = f"{name}-worker"
            workers[label] = CONTEXT.Event()
            start_process(processes, label, run_worker, name, stop, workers[label], services_ready)
    return workers


def stop_services(processes, stop, services_ready):
    stop.set()
    services_ready.set()
    deadline = time.monotonic() + 10
    for child in processes:
        child.join(max(0, deadline - time.monotonic()))
        if child.is_alive():
            child.kill()
            child.join()


def handle_shutdown(signum, frame):
    raise KeyboardInterrupt


@contextmanager
def running_services():
    ports = check_available_ports()
    for key in list(os.environ):
        if key.startswith("MYSQL_ADMIN_"):
            del os.environ[key]

    processes = []
    stop = CONTEXT.Event()
    services_ready = CONTEXT.Event()
    previous_handler = signal.signal(signal.SIGTERM, handle_shutdown)
    try:
        start_services(ports, processes, stop)
        workers = start_workers(processes, stop, services_ready)
        wait_until_ready(ports, processes, workers)
        services_ready.set()
        yield f"http://127.0.0.1:{ports['web']}", processes
    finally:
        signal.signal(signal.SIGTERM, previous_handler)
        stop_services(processes, stop, services_ready)
