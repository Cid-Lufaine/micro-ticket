#!/usr/bin/env bash
# CPU por contenedor desde los cgroups (docker stats solo da una muestra cada 2 s).
# Uso: cpu_sampler.sh start <segundos entre muestras> | stop <archivo>
# Cada línea: hora nombre usage_usec throttled_usec memoria. "vm" es toda la máquina virtual de Docker. Sin acceso a docker.sock.
set -euo pipefail
export MSYS_NO_PATHCONV=1
name=ticketguard-cpu-sampler
case "$1" in
  start)
    docker rm -f "$name" >/dev/null 2>&1 || true
    list=$(docker ps --no-trunc --format '{{.ID}} {{.Names}}' | grep ticketguard)
    docker run -d --name "$name" --cgroupns=host -v /sys/fs/cgroup:/cg:ro -e LIST="$list" -e EVERY="$2" alpine:3 sh -c '
      echo "$LIST" >/tmp/n
      while :; do
        d=$(cut -d" " -f1 /proc/uptime); now=$(date +%s)
        awk -v d="$d" -v now="$now" "FILENAME==\"/proc/meminfo\"{m[\$1]=\$2;next} /^cpu /{u=(\$2+\$3+\$4+\$7+\$8+\$9)*10000} END{printf \"%s %s vm %.0f 0 %.0f\\n\", d, now, u, (m[\"MemTotal:\"]-m[\"MemAvailable:\"])*1024}" /proc/meminfo /proc/stat
        while read -r i n; do
          f=/cg/docker/$i
          [ -r "$f/cpu.stat" ] || continue
          awk -v d="$d" -v n="$n" -v now="$now" "/^usage_usec/{u=\$2} /^throttled_usec/{t=\$2} END{printf \"%s %s %s %s %s \", d, now, n, u, t+0}" "$f/cpu.stat"
          cat "$f/memory.current"
        done </tmp/n
        sleep "$EVERY"
      done' >/dev/null
    ;;
  stop)
    docker stop -t 1 "$name" >/dev/null
    docker logs "$name" >"$2" 2>/dev/null
    docker rm "$name" >/dev/null
    ;;
esac
