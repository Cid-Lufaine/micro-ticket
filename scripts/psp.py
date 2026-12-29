"""Failures of psp-sim to try the decline and the uncertain payment by hand.

  bash scripts/run.sh psp --approval-rate 1
  bash scripts/run.sh psp --delay-ms 8000        # uncertain order that ends PAID
  bash scripts/run.sh psp --mode down
  bash scripts/run.sh psp --reset                # 70 %, 100–500 ms
"""
import argparse
import json
import urllib.request

parser = argparse.ArgumentParser(prog="psp")
parser.add_argument("--mode", choices=["normal", "slow", "down"], default="normal")
parser.add_argument("--approval-rate", type=float)
parser.add_argument("--delay-ms", type=int)
parser.add_argument("--reset", action="store_true")
args = parser.parse_args()
faults: dict = {"mode": args.mode}
if args.reset:
    faults = {"mode": "normal", "approval_rate": 0.7, "delay_min_ms": 100, "delay_max_ms": 500}
if args.approval_rate is not None:
    faults["approval_rate"] = args.approval_rate
if args.delay_ms is not None:
    faults |= {"delay_min_ms": args.delay_ms, "delay_max_ms": args.delay_ms}
request = urllib.request.Request("http://psp-sim:8000/psp/admin/faults", json.dumps(faults).encode(),
                                 {"Content-Type": "application/json"})
print(urllib.request.urlopen(request, timeout=5).read().decode())
