"""The agent's own Debian machine (rootless namespaces + chroot, see vm.sh): apt, go and anything else without touching the server."""
import asyncio
import shutil
import time
from pathlib import Path

VM_SH = Path(__file__).parent / "vm.sh"
VM_HINT = ("По умолчанию true: команда идёт в твою Debian-машину, там ты root, можно apt install, ставить go, node и что угодно; "
           "workspace там — /workspace, и команда уже стартует в ней: путь fs workspace/proj — это просто proj (cd proj). Docker и cgroups там недоступны: собирай и тестируй напрямую. false — выполнить прямо на сервере")


def vm_root(store) -> Path:
    return Path(store.root) / "vm"


def vm_ready(store) -> bool:
    return (vm_root(store) / "usr/bin/apt-get").exists()


def vm_command(store, command: str, cwd: str = "") -> tuple[str, dict]:
    if not vm_ready(store):
        raise ValueError("Своей машины пока нет на этом сервере: запусти команду без vm.")
    rel = (cwd or "").strip("/")
    rel = rel[len("workspace"):].strip("/") if rel == "workspace" or rel.startswith("workspace/") else rel
    lim = vm_limits(store)
    return f"nice -n 10 ionice -c3 -t prlimit --nproc={lim['procs']} --fsize={lim['fileGb'] << 30} sh {VM_SH}", {
        "VM_MEM_KB": str(lim["memMb"] << 10),
        "VM_MINFREE_KB": str(int(lim["minFreeGb"] * (1 << 20))),"VM_ROOT": str(vm_root(store)), "VM_WS": str(store.workspace), "VM_CWD": rel, "VM_CMD": command,
        **({"VM_LAYER": str(store.layer)} if getattr(store, "layer", None) else {})}


DEFAULTS = {"memMb": 3072, "procs": 1024, "diskGb": 6, "fileGb": 4, "minFreeGb": 1.5}
_size = {"t": 0.0, "kb": 0}


def vm_limits(store) -> dict:
    s = store.settings().get("vmLimits") or {}
    return {k: type(v)(s.get(k) or v) for k, v in DEFAULTS.items()}


async def vm_size_kb(store, fresh=False) -> int:
    if fresh or time.time() - _size["t"] > 120:
        p = await asyncio.create_subprocess_exec("du", "-sxk", str(vm_root(store)), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out = (await p.communicate())[0].split()
        _size.update(t=time.time(), kb=int(out[0]) if out else 0)
    return _size["kb"]


async def vm_guard(store):
    """Refuse to start when the machine is over its disk budget or the host disk is nearly full."""
    lim, free = vm_limits(store), shutil.disk_usage(store.root).free / (1 << 30)
    if free < lim["minFreeGb"]:
        raise ValueError(f"На сервере осталось {free:.1f} ГБ (минимум {lim['minFreeGb']} ГБ): освободи место через vm_clean или удали лишнее в /workspace.")
    used = await vm_size_kb(store) / (1 << 20)
    if used > lim["diskGb"]:
        raise ValueError(f"Машина занимает {used:.1f} ГБ при лимите {lim['diskGb']} ГБ: запусти vm_clean или удали ненужные пакеты (apt purge).")


async def vm_status(store) -> str:
    lim, du = vm_limits(store), shutil.disk_usage(store.root)
    used = await vm_size_kb(store, True) / (1 << 20)
    return (f"Машина: {used:.1f} из {lim['diskGb']} ГБ; на сервере свободно {du.free / (1 << 30):.1f} ГБ (остановлю команды при < {lim['minFreeGb']} ГБ).\n"
            f"Лимиты на команду: память {lim['memMb']} МБ, процессов {lim['procs']}, файл до {lim['fileGb']} ГБ; приоритет CPU и диска понижен.")


CLEAN = "apt-get clean; rm -rf /tmp/* /var/tmp/* /root/.cache/* /var/lib/apt/lists/*; command -v go >/dev/null && go clean -cache -modcache; command -v npm >/dev/null && npm cache clean --force; true"
