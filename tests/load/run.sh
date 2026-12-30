#!/usr/bin/env bash
# Experiments of Phase 5 (stacks running and a 5,000-user seed). Results in tests/load/results/<date>-<name>/.
#   run.sh e1 [repetitions]             E1 a, b, c (with d) and e; SCENARIOS="a b" to choose; FROM_REP=n resumes
#   run.sh e2 <name> [r] [cap|nocap]    r: reservation instances; nocap: admission without a cap and at 80/s
#     USERS=n: n × 10 waiting. FROM and TO: window of the analysis. VARIANT: test compose file.
#   run.sh e3e | e3f                    one queue instance killed; one payment instance killed during a sell-out (VARIANT=max)
#   run.sh e2full | e3b | e3c | e3d | e6 | e20 (M20: 20 logins/s, USERS × 0,5)
#   run.sh e7 [n]                       E7 and catalogue phase of E2, with n catalog instances (RATE=1000 queries per second)
#   VARIANT=pay3: three payment instances. BUYERS=n: buyers of e1 e (1,500).
#   VARIANT=max: the whole machine (more instances and memory); RESERVATIONS=n instances of reservation outside e2.
#   KEEP_STACK=1: does not go back to the normal configuration at the end, for several runs in a row (round.sh).
# E3 a: scripts/verify_h3.sh (slow psp-sim and payment stopped, with the real 120 s).
set -euo pipefail
cd "$(dirname "$0")/../.."
export MSYS_NO_PATHCONV=1 LOAD_CPUS="${LOAD_CPUS:-4}"
export EDGE_RATE_PER_SEC=0 # every simulated user comes from the generator's address: no per-IP limit (M14)
source scripts/signing-key.sh # tokens of the simulated users
VARIANT="${VARIANT:-}" # tests/load/variants/<variant>.{platform,event}.yaml, only for tests (E2)
ISOLATED=1
compose() {
  local extra=()
  if [ "$1" = platform ]; then
    [ -z "$ISOLATED" ] || extra+=(-f tests/load/variants/redis.yaml)
    [ ! -e "tests/load/variants/$VARIANT.platform.yaml" ] || extra+=(-f "tests/load/variants/$VARIANT.platform.yaml")
  elif [ -e "tests/load/variants/$VARIANT.event.yaml" ]; then
    extra+=(-f "tests/load/variants/$VARIANT.event.yaml")
  fi
  docker compose --progress quiet --env-file .env -f "deploy/$1/compose.yaml" "${extra[@]}" "${@:2}"
}
tool() { compose platform --profile tools run --rm -T --no-deps load "$@" </dev/null; }
# Without parallel workers: with the data of many runs they do not fit in the container's /dev/shm (64 MB).
sql() { compose event exec -T -e PGOPTIONS='-c max_parallel_workers_per_gather=0' reservation-db sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At'; }
# A separate Redis: the open events of other tests use the worker's CPU and their data fills the memory.
fresh() {
  compose platform up -d --wait --wait-timeout 120 redis-queue
  docker inspect ticketguard-platform-redis-queue-1 --format '{{json .Mounts}}' | grep redis_load >/dev/null || exit 1
  compose platform exec -T redis-queue redis-cli FLUSHALL </dev/null >/dev/null
  compose platform up -d --force-recreate --wait --wait-timeout 120 queue-service
}
restore() {
  trap - EXIT
  set +e
  docker rm -f ticketguard-loadgen ticketguard-loadwatch ticketguard-cpu-sampler >/dev/null 2>&1 || true
  unset EDGE_RATE_PER_SEC ADMISSION_RATE_PER_SEC ADMISSION_CAP_ACTIVE_PASSES HOLD_DURATION_SEC
  if [ -n "${KEEP_STACK:-}" ]; then
    bash scripts/run.sh psp --reset >/dev/null || true
    rmdir tests/load/results/.lock
    return
  fi
  VARIANT='' ISOLATED=''
  compose platform up -d --wait --wait-timeout 120 redis-queue traefik api-gateway queue-service psp-sim catalog-service payment-service
  compose event up -d --wait --wait-timeout 120 --scale reservation-service=2 reservation-service event-gateway
  bash scripts/run.sh psp --reset >/dev/null || true
  rmdir tests/load/results/.lock
}
# Two runs at once disturb each other.
mkdir -p tests/load/results
mkdir tests/load/results/.lock || { echo "A run is in progress (or tests/load/results/.lock was left behind)" >&2; exit 1; }
trap restore EXIT
trap 'exit 130' INT TERM

begin() { # name, class, [--closed]
  fresh
  out="tests/load/results/$(date +%Y%m%d-%H%M%S)-$1"
  in="/load/${out#tests/load/}"
  mkdir -p "$out"
  event=$(tool python prepare.py "${@:2}" | tail -1 | tr -d '\r')
  compose platform --profile tools run -d --no-deps --name ticketguard-loadwatch load \
    python watch.py "$event" "$in/admissions.jsonl" >/dev/null
  sleep 5 # event received by queue and reservation
}
start() { # -e VAR=value ..., and then the arguments of locust
  local env=()
  while [ "${1:-}" = -e ]; do env+=(-e "$2"); shift 2; done
  compose platform --profile tools run -d --no-deps --name ticketguard-loadgen -e OUT="$in" "${env[@]}" load \
    locust --headless --only-summary --exit-code-on-error 0 --stop-timeout 10 "$@" >/dev/null
  bash tests/load/lib/cpu_sampler.sh start 0.5
}
finish() { # [from to]: window of the analysis in seconds
  local code bad
  code=$(docker wait ticketguard-loadgen)
  [ -z "${HOOK:-}" ] || bash "$HOOK" "$out" || true # measurements when the load ends
  bash tests/load/lib/cpu_sampler.sh stop "$out/cpu.txt"
  docker logs ticketguard-loadgen >"$out/locust.log" 2>&1
  docker rm -f ticketguard-loadgen >/dev/null
  sleep 3
  docker rm -f ticketguard-loadwatch >/dev/null
  echo "SELECT status, count(*) FROM seats WHERE event_id='$event' GROUP BY 1;
    SELECT 'tickets', count(*) FROM tickets WHERE event_id='$event' AND status='ISSUED'" | sql | tee "$out/seats.txt"
  tool python analyze.py "$in" "$@"
  docker ps -aq --filter name=ticketguard- | xargs docker inspect --format '{{.RestartCount}} {{.Name}}' | grep -v '^0 ' | tee "$out/restarts.txt" || true
  sql <tests/invariants/holds.sql >"$out/invariants.txt"
  bad=$(wc -l <"$out/invariants.txt")
  if [ "$bad" = 0 ]; then echo "OK  invariants: no violation"
  else echo "FAILED: $bad invariants broken"; head -5 "$out/invariants.txt"; fi
  tool python prepare.py end
  echo "locust ended with $code; results in $out"
}

compose platform --profile tools build -q load >&2
compose platform up -d --no-deps --wait --wait-timeout 120 traefik api-gateway # without the per-IP limit
[ -z "$VARIANT" ] || compose platform up -d --no-deps --wait --wait-timeout 120 payment-service
if [ "$VARIANT" = max ]; then
  compose event up -d --wait --wait-timeout 120 --scale reservation-service="${RESERVATIONS:-4}" event-gateway reservation-service
  sleep 15 # health checks of the gateways
fi
case "${1:-}" in
  e1)
    for rep in $(seq "${FROM_REP:-1}" "${2:-10}"); do
      for s in ${SCENARIOS:-a b c e}; do
        echo "== E1 $s, repetition $rep"
        class=B n=200
        [ "$s" != c ] || n=40
        [ "$s" != e ] || { class=C; n="${BUYERS:-1500}"; }
        begin "e1$s-$rep" $class
        start -e SCENARIO="$s" -e REP="$rep" -e BUYERS="${BUYERS:-1500}" -f e1.py -u $n -r $n -t 8m
        finish
      done
    done ;;
  e2)
    if [ "${4:-cap}" = nocap ]; then
      export ADMISSION_RATE_PER_SEC=80 ADMISSION_CAP_ACTIVE_PASSES=1000000
    fi
    compose platform up -d --force-recreate --wait --wait-timeout 120 queue-service api-gateway traefik
    compose event up -d --wait --wait-timeout 120 event-gateway
    compose event up -d --wait --wait-timeout 120 --scale reservation-service="${3:-2}" reservation-service
    sleep 35 # health checks of the gateways and start of the worker (IMP-11)
    begin "e2-$2" B
    start -e LOCUST_PROCS=4 -f e2.py --processes 4 -u "${USERS:-1000}" -r 8.4 -t "${DURATION:-260}s"
    finish "${FROM:-135}" "${TO:-250}" ;;
  e20)
    # M20: needs neither an event nor a separate Redis.
    out="tests/load/results/$(date +%Y%m%d-%H%M%S)-e20"
    in="/load/${out#tests/load/}"
    mkdir -p "$out"
    start -e RUN="$(date +%s)" -f e20.py -u "${USERS:-40}" -r "${USERS:-40}" -t "${DURATION:-130}s"
    docker wait ticketguard-loadgen >/dev/null
    bash tests/load/lib/cpu_sampler.sh stop "$out/cpu.txt"
    docker logs ticketguard-loadgen >"$out/locust.log" 2>&1
    docker rm -f ticketguard-loadgen >/dev/null
    tool python analyze.py "$in" "${FROM:-10}" "${TO:-130}"
    docker ps -aq --filter name=ticketguard- | xargs docker inspect --format '{{.RestartCount}} {{.Name}}' | grep -v '^0 ' | tee "$out/restarts.txt" || true
    echo "results in $out" ;;
  e2full)
    begin e2full C --closed
    start -f e2full.py -u 100 -r 100 -t 60s
    finish ;;
  e3b|e3d|e3e)
    begin "$1" B
    start -f e3.py -u 605 -r 605 -t 6m
    until [ -e "$out/loading" ]; do
      [ "$(docker inspect ticketguard-loadgen --format '{{.State.Running}}')" = true ] || exit 1
      sleep 0.5
    done
    sleep 10
    if [ "$1" = e3d ]; then mapfile -t target < <(compose platform ps -q queue-service) # every instance
    elif [ "$1" = e3e ]; then mapfile -t target < <(compose platform ps -q queue-service); target=("${target[0]}")
    else mapfile -t target < <(compose event ps -q reservation-service); target=("${target[0]}"); fi # one; its number changes when it is recreated
    echo "$(date +%s.%N) kill -9 ${target[*]}" | tee "$out/fault.txt"
    docker kill "${target[@]}" >/dev/null
    sleep 15
    echo "$(date +%s.%N) start ${target[*]}" | tee -a "$out/fault.txt"
    docker start "${target[@]}" >/dev/null
    finish ;;
  e3f) # sell-out (E1 e) with one of the payment instances killed while people pay
    begin e3f C
    start -e SCENARIO=e -e REP="${2:-1}" -f e1.py -u 1500 -r 1500 -t 8m
    until grep -qs '^pay,' "$out"/requests-*.csv; do
      [ "$(docker inspect ticketguard-loadgen --format '{{.State.Running}}')" = true ] || exit 1
      sleep 0.5
    done
    sleep 5
    mapfile -t target < <(compose platform ps -q payment-service)
    [ "${#target[@]}" -ge 2 ] || { echo "Needs several payment instances: VARIANT=max" >&2; exit 1; }
    echo "$(date +%s.%N) kill -9 ${target[0]}" | tee "$out/fault.txt"
    docker kill "${target[0]}" >/dev/null
    sleep 15
    echo "$(date +%s.%N) start ${target[0]}" | tee -a "$out/fault.txt"
    docker start "${target[0]}" >/dev/null
    finish ;;
  e3c) # the whole purchase side killed for 20 s while the availability is queried (M10), and time until ready (M9)
    begin e3c --catalog
    start -e LOCUST_PROCS=4 -e RATE=200 -e CHANGERS=0 -f e7.py --processes 4 -u 100 -r 100 -t 80s
    sleep 20
    mapfile -t target < <(compose event ps -q reservation-db reservation-service reservation-worker event-gateway)
    [ "${#target[@]}" -ge 5 ] || { echo "Containers of the event stack are missing" >&2; exit 1; }
    echo "$(date +%s.%N) kill -9 ${target[*]}" | tee "$out/fault.txt"
    docker kill "${target[@]}" >/dev/null
    sleep 20
    echo "$(date +%s.%N) start ${target[*]}" | tee -a "$out/fault.txt"
    docker start "${target[@]}" >/dev/null
    until [ "$(docker inspect --format '{{.State.Health.Status}}' "${target[@]}" | sort -u)" = healthy ]; do sleep 0.5; done
    echo "$(date +%s.%N) ready" | tee -a "$out/fault.txt"
    finish 5 75 ;;
  e7) # catalogue phase of E2 (M1, M4) and age of the availability (M7)
    compose platform up -d --wait --wait-timeout 120 --scale catalog-service="${2:-2}" catalog-service
    sleep 10 # health checks of the gateway
    begin "e7-c${2:-2}${RATE:+-rate$RATE}" --catalog
    start -e LOCUST_PROCS=4 -e RATE="${RATE:-1000}" -f e7.py --processes 4 -u $((${RATE:-1000} / 2 + 4)) -r 100 -t "${DURATION:-90}s"
    finish "${FROM:-20}" "${TO:-85}" ;;
  e6)
    HOLD_DURATION_SEC=30 compose event up -d --wait --wait-timeout 120 reservation-service
    sleep 10
    bash scripts/run.sh psp --approval-rate 0 >/dev/null
    begin e6 B
    start -f e6.py -u 100 -r 100 -t 6m
    finish ;;
  *) sed -n 2,12p "$0"; exit 2 ;;
esac
