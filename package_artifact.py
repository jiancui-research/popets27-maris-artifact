#!/usr/bin/env python3
"""Export the four-claim artifact package to a clean directory, preserving the working repository."""
import argparse,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parent
FILES=('README.md','ARTIFACT-APPENDIX.md','VALIDATION.md','LICENSE','NOTICE','.env.example','.gitignore','pyproject.toml','uv.lock','reproduce_artifact.py','reproduce_paper.py','package_artifact.py')
DIRS=('src','tests','evaluation','examples','baselines','benchmarks','policy_generation','usecase_hospitalgpt','usecase_hospitalgpt_langgraph','usecase_optiguide','usecase_travelagent','.devcontainer')
EXCLUDE={'.venv','__pycache__','.pytest_cache','.ruff_cache','.DS_Store','.env','logs','backup','.git','node_modules','vendored'}
def export(out):
 if out.exists():raise FileExistsError(out)
 out.mkdir(parents=True)
 for name in FILES:
  if (ROOT/name).is_file():shutil.copyfile(ROOT/name,out/name)
 for name in DIRS:
  if not (ROOT/name).exists():continue
  for p in (ROOT/name).rglob('*'):
   rel=p.relative_to(ROOT)
   if not p.is_file() or any(part in EXCLUDE for part in rel.parts) or p.suffix in ('.pyc','.sqlite'):continue
   target=out/rel;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,target)
 print(out)
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('destination',type=Path);a=p.parse_args();export(a.destination.resolve())
