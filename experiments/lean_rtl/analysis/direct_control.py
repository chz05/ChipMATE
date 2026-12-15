"""Paired single-draw diagnostic on SC. No test or implementation is in the prompt."""
import argparse
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from batch import BASELINE_SETTINGS, predict, verify_service
import bench_chipbench as sc

OUT=ROOT/'analysis/direct_sc'
RUN=ROOT/'runs/fp8_all'


def run_paths():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--precision', choices=['fp8','bf16'],default='fp8')
    parser.add_argument('--workers', type=int, choices=range(1,31), default=2)
    args=parser.parse_args()
    if args.precision=='bf16':
        return args, ROOT/'analysis/direct_sc_bf16', ROOT/'runs/bf16_all'
    return args, OUT, RUN


def sample(task):
    out=OUT/task['id']
    out.mkdir(exist_ok=True,parents=True)
    original=(RUN/'chipbench'/task['id']/'sample_0'/'prompt.txt').read_text()
    spec=task['question'].strip()
    if spec not in original:
        raise ValueError(task['id'])
    header=task['header']
    request=f"""Write synthesizable Verilog or SystemVerilog for the following hardware specification. Return exactly one complete module, TopModule, in a single verilog code block. Include the module declaration with the specified port names, directions and widths. Choose appropriate output types. No testbench, system tasks, external files, tools or commentary.

Hardware specification:
{spec}

Target interface:
{header}
"""
    if OUT.name=='direct_sc_bf16' and (ROOT/'analysis/direct_sc'/task['id']/'prompt.txt').read_text()!=request:
        raise ValueError('FP8 direct prompt mismatch for '+task['id'])
    if (out/'response.json').exists() and (out/'prompt.txt').read_text() != request:
        raise ValueError('Cached prompt mismatch for '+task['id'])
    ans=predict(request,out,'chipbench',0,params=BASELINE_SETTINGS)
    # Some replies include diagrams in unlabelled fences as well as one RTL block.
    blocks=re.findall(r'```(?:verilog|systemverilog|sv)[ \t]*\n(.*?)```',ans['content'],re.S|re.I)
    if not blocks:
        blocks=re.findall(r'```[ \t]*\n(.*?)```',ans['content'],re.S)
    text=blocks[0] if len(blocks)==1 else ans['content'].strip()
    (out/'candidate.sv').write_text(text+'\n')
    print(task['name'],ans['finish'],ans['usage']['completion_tokens'],flush=True)


if __name__=='__main__':
    args,OUT,RUN=run_paths()
    verify_service(args.precision)
    items=sc.tasks()
    assert len(items)==30 and all(t['subset']=='self_contain' for t in items)
    with ThreadPoolExecutor(args.workers) as pool:
        list(pool.map(sample,items))
    verify_service(args.precision)
