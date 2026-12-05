#!/usr/bin/env python3
"""Offline four-claim reproduction. Python 3.11+ standard library only."""
import json,os,subprocess,sys,time
from pathlib import Path
if sys.version_info<(3,11):
 sys.exit(f"Error: Python 3.11 or newer is required (running Python {sys.version.split()[0]}).")
ROOT=Path(__file__).resolve().parent

def main():
 start=time.monotonic()
 # Child interpreters use isolated mode: no user packages or sibling PYTHONPATH.
 env={k:v for k,v in os.environ.items() if k not in ('PYTHONPATH','OPENAI_API_KEY','ANTHROPIC_API_KEY')}
 def run(*args):subprocess.run([sys.executable,'-I','-S',*map(str,args)],cwd=ROOT,env=env,check=True)
 run(ROOT/'reproduce_paper.py','--all')
 run(ROOT/'evaluation/scripts/unresolved.py')
 run(ROOT/'evaluation/baseline_10/scripts/reproduce.py')
 out=ROOT/'evaluation/results/decision_audit'
 if out.exists():
  # Only the two generated audit outputs; never evidence files.
  for name in ('report.json','decisions.jsonl'):
   (out/name).unlink(missing_ok=True)
 run(ROOT/'evaluation/scripts/decision_audit.py','--root',ROOT/'evaluation','--out',out)
 stress=ROOT/'evaluation/results/stress_audit.json'
 stress.unlink(missing_ok=True)
 run(ROOT/'evaluation/stress/audit.py',ROOT/'evaluation/stress/evidence_20261107','--out',stress)
 run(ROOT/'evaluation/scripts/check_paper.py')
 print(f'Completed in {time.monotonic()-start:.1f}s. Read evaluation/results/REPORT.md')
if __name__=='__main__':main()
