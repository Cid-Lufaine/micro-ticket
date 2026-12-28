#!/usr/bin/env bash
# Crea un evento de prueba eligiendo cuándo abre la fila y cuándo empieza la venta.
# Uso: bash scripts/nuevo-evento.sh <seg_fila> <seg_venta> [ciudad]
#   bash scripts/nuevo-evento.sh 0 3600      fila abierta ya, venta en 1 h
#   bash scripts/nuevo-evento.sh 60 300      fila en 1 min, venta en 5 min
set -euo pipefail
cd "$(dirname "$0")/.."

if [ $# -lt 2 ] || ! [[ "$1" =~ ^[0-9]+$ && "$2" =~ ^[0-9]+$ ]]; then
  echo "Uso: $0 <seg_fila> <seg_venta> [ciudad]   (segundos desde ahora, seg_fila <= seg_venta)" >&2
  exit 2
fi
if [ "$1" -gt "$2" ]; then
  echo "La fila no puede abrir después de la venta: seg_fila ($1) > seg_venta ($2)" >&2
  exit 2
fi

exec bash scripts/run.sh seeder event --queue-in "$1" --opens-in "$2" --city "${3:-Puebla}"
