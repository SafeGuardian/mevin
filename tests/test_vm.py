import pytest

from mevin.store import Store
from mevin.tools import build_tools
from mevin.vm import VM_SH, vm_command


def test_vm_command(tmp_path):
    st = Store(tmp_path)
    with pytest.raises(ValueError):
        vm_command(st, "apt-get install -y golang")
    (tmp_path / "vm/usr/bin").mkdir(parents=True)
    (tmp_path / "vm/usr/bin/apt-get").write_text("")
    cmd, env = vm_command(st, "go version", "workspace/proj/")
    assert cmd.endswith(f"sh {VM_SH}") and "prlimit --nproc=1024" in cmd and env["VM_MEM_KB"] == str(3072 << 10) and env["VM_CMD"] == "go version" and env["VM_CWD"] == "proj"
    assert env["VM_ROOT"] == str(tmp_path / "vm") and env["VM_WS"] == str(st.workspace)
    assert vm_command(st, "ls", "workspace")[1]["VM_CWD"] == ""
    by = {t.name: t for t in build_tools(st)}
    assert "vm" in by["shell_exec"].params


def test_vm_guard(tmp_path):
    import asyncio
    from mevin import vm
    st = Store(tmp_path)
    (tmp_path / "vm/usr/bin").mkdir(parents=True)
    (tmp_path / "vm/usr/bin/apt-get").write_text("")
    st.save_settings({**st.settings(), "vmLimits": {"diskGb": 6, "procs": 50}})
    assert "--nproc=50" in vm_command(st, "ls")[0]
    vm._size.update(t=1e18, kb=7 << 20)
    with pytest.raises(ValueError, match="лимите 6"):
        asyncio.run(vm.vm_guard(st))
    vm._size.update(t=1e18, kb=1 << 20)
    asyncio.run(vm.vm_guard(st))
    vm._size.update(t=0, kb=0)
