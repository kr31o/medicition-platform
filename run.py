import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True


def main():
    if len(sys.argv) != 1:
        sys.exit("شغّل python run.py فقط. للإيقاف اضغط Ctrl+C في النافذة نفسها.")
    root = Path(__file__).resolve().parent
    if not (root / ".env").is_file():
        sys.exit("أكمل التثبيت أولًا باستخدام first/install.py.")

    from backend.runtime import check_processes, running_services

    with running_services() as (ports, processes):
        for name, port in ports.items():
            address = f"http://127.0.0.1:{port}" if name == "web" else port
            print(f"{name:<14} {address}", flush=True)
        while True:
            time.sleep(1)
            check_processes(processes)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except ModuleNotFoundError as error:
        sys.exit(f"المكتبة {error.name} مفقودة. نفّذ python -m pip install -r requirements.txt")
    except (OSError, RuntimeError) as error:
        sys.exit(str(error))
