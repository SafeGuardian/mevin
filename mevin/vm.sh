#!/bin/sh
# The agent's own Debian: user+mount+pid namespaces, pivot_root into $VM_ROOT so the host tree is gone. Root inside, the service user outside.
exec unshare --map-auto --map-root-user --mount --pid --fork --kill-child sh -c '
set -e
R="$VM_ROOT"
mount --bind "$R" "$R"
mount --rbind /dev "$R/dev"
mount -t proc proc "$R/proc"
mkdir -p "$R/workspace" "$R/.old"
mount --bind "$VM_WS" "$R/workspace"
cat /etc/resolv.conf > "$R/etc/resolv.conf"
if [ -n "$VM_LAYER" ]; then
  # a sub-agent: the shared Debian is read-only, writes go to its worktree and its own /tmp, /var/tmp and HOME
  mkdir -p "$VM_LAYER/tmp" "$VM_LAYER/vartmp"
  mount -o remount,bind,ro "$R"
  mount --bind "$VM_LAYER/tmp" "$R/tmp"
  mount --bind "$VM_LAYER/vartmp" "$R/var/tmp"
fi
cd "$R"
pivot_root . .old
cd /
/.old/usr/bin/umount -l /.old
H=/root; if [ -n "$VM_LAYER" ]; then H=/tmp/home; mkdir -p $H; fi
export HOME=$H PATH=/usr/local/go/bin:/root/go/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin LANG=C.UTF-8 DEBIAN_FRONTEND=noninteractive
( while sleep 3; do
  m=0; for f in /proc/[0-9]*/statm; do read a r b < "$f" 2>/dev/null && m=$((m + r * 4)); done
  set -- $(df -Pk / | tail -1)
  if [ "$m" -gt "$VM_MEM_KB" ]; then echo "[машина: процессы заняли $((m >> 10)) МБ при лимите $((VM_MEM_KB >> 10)) МБ — остановлены]"; kill -9 -1; fi
  if [ "$4" -lt "$VM_MINFREE_KB" ]; then echo "[машина: на сервере кончается место — процессы остановлены, запусти vm_clean]"; kill -9 -1; fi
done ) &
exec /bin/bash -c "cd \"/workspace/\$VM_CWD\" 2>/dev/null || cd /workspace; eval \"\$VM_CMD\""
'
