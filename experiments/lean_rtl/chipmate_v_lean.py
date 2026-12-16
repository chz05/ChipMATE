"""Run ChipMATE-V-9B with Goedel alone, preserving the original paired agent."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path

import paired_agents as pair
import paired_audit as audit
from legacy_inputs import ARMS, SIZES, _Archive
from paired_audit import canonical, require

OUT = pair.ROOT/'runs/chipmate_v_lean'


def config(data):
    require(Counter(k.split('/')[0] for k in data)==SIZES, 'Unexpected suite sizes')
    cfg = pair.config(data, False)
    del cfg['roles']['python']
    del cfg['checkpoints']['P']
    cfg['thinking_disabled'] = ['L']
    require(cfg['roles']=={'verilog':'V','lean':'L'} and set(cfg['checkpoints'])=={'V','L'},
            'Unexpected model roles')
    for name in ('chipmate_v_lean.py','legacy_inputs.py','paired_audit.py'):
        cfg['scripts'][name] = pair.sha(pair.ROOT/name)
    return cfg


def trajectory(out, key, row, agents, simulator, checks):
    # The initial pool is shared between the first-candidate control and Lean.
    header = row['header']
    question = row['question'].strip()+'\n\nRequired module interface:\n'+header.strip()
    signal = pair.sim.stimuli(header,pair.SEED)
    question_v = pair.prompts.build_v_prompt(question,0,[],'')
    reqs = pair.ask_many(agents['verilog'],out/'first'/key,'v',question_v,pair.SEED)
    codes = [pair.sim.prepare_dut(pair.prompts.extract_verilog(f.result()),signal.top) for f in reqs]
    first = pair.candidate(out/'first',key,codes[0])
    sims = [simulator.submit(pair.sim.verilog,c,signal) for c in codes]
    lean = pair.trace_arm(out,key,'lean',question,header,(signal,codes,sims),agents,simulator,checks)
    for f in sims:
        f.result()
    return dict(first=first,lean=lean)


def generate(out, data, cfg, workers):
    pair.space(out)
    for arm in ARMS:
        root = out/arm
        root.mkdir(exist_ok=True)
        require(not any((root/name).exists() for name in
                        ('evaluation','scoring.json','scores.json')), 'Generation closed')
        pair.seal(root/'manifest.json',dict(cfg,arm=arm))
    with ExitStack() as stack:
        agents = {role:pair.Inference(k,stack) for role,k in cfg['roles'].items()}
        simulator, checks, active = [stack.enter_context(ThreadPoolExecutor(n))
                                     for n in (16,20,workers)]
        keys = sorted(data,key=lambda k:(k.startswith('vev2/'),-len(data[k]['question']),k))
        jobs = {active.submit(trajectory,out,k,data[k],agents,simulator,checks):k for k in keys}
        records = {}
        for f in as_completed(jobs):
            records[jobs[f]] = f.result()
            print(f'{len(records)}/{len(data)}',jobs[f],flush=True)
    require(cfg==config(pair.public()), 'Changed generation inputs')
    for arm in ARMS:
        root = out/arm
        pair.seal(root/'frozen.json',dict(manifest_sha256=pair.sha(root/'manifest.json'),
                  tasks={k:records[k][arm] for k in sorted(data)}))


def check_task(archive, key, row, frozen, counts):
    """Reconstruct both prompts and every turn winner from recorded cross-checks."""
    q = row['question'].strip()+'\n\nRequired module interface:\n'+row['header'].strip()
    first, lean = (archive.out/a/key for a in ARMS)
    best, code, selected, fallback = -1., '', None, None
    v = ref = vm = rm = ''
    history = []
    for t in range(pair.TURNS):
        sig = pair.sim.stimuli(row['header'],pair.SEED+t)
        folder = lean/f'turn_{t}'
        vp = pair.prompts.build_v_prompt(q,t,[v] if t else [],vm)
        rp = pair.lean_reference.build_prompt(q,sig.inputs,sig.outputs,t,ref,rm)
        vr = audit.responses(archive,folder if t else first,'v','V',vp,pair.SEED+pair.PAIRS*t,counts)
        rr = audit.responses(archive,folder,'r','L',rp,pair.SEED+pair.PAIRS*(pair.TURNS+t),counts)
        codes = [pair.sim.prepare_dut(pair.prompts.extract_verilog(x),sig.top) for x in vr]
        refs = [pair.lean_reference.extract(x) for x in rr]
        if not t:
            audit.submission(archive,first,frozen['first'][key],codes[0])
        checks, errors = zip(*(audit.check_pair(archive,folder/str(i)/'check.json',sig,c,r,counts)
                               for i,(c,r) in enumerate(zip(codes,refs,strict=True))))
        j, score = pair.rank(checks)
        history.append(dict(picked=j,rates=[c['match_rate'] for c in checks],errors=list(errors)))
        if score>best:
            best,code,selected = score,codes[j],[t,j]
        if codes[j]:
            v,fallback = codes[j],[t,j]
        ref = refs[j] or ref
        if best==1.:
            break
        vm = pair.feedback.format_v_feedback(checks[j]).replace('Python','Lean')
        rm = pair.feedback.format_p_feedback(checks[j]).replace('Python','Lean')
    audit.submission(archive,lean,frozen['lean'][key],code or v,selected=selected or fallback,
                     history=history,best=best)


def verify(out, data, cfg):
    archive = _Archive(out)
    frozen = {}
    for arm in ARMS:
        root = out/arm
        recorded = archive.read(root/'manifest.json')
        record = archive.read(root/'frozen.json')
        require(canonical(recorded)==canonical(dict(cfg,arm=arm))
                and record['manifest_sha256']==archive.files[arm+'/manifest.json']
                and record['tasks'].keys()==data.keys(), 'Incorrect generation archive')
        frozen[arm] = record['tasks']
    counts = Counter()
    for k,row in data.items():
        check_task(archive,k,row,frozen,counts)
    archive.verify_files(data)
    summary = dict(tasks=len(data),requests=dict(counts),sha256=audit.digest(canonical(archive.files)))
    pair.seal(out/'audit.json',summary)
    print(summary)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase',choices=('check','generate','audit'))
    parser.add_argument('--out',type=Path,default=OUT)
    parser.add_argument('--workers',type=int,default=96,choices=range(1,201),metavar='N')
    args = parser.parse_args()
    os.umask(0o077)
    data = pair.public()
    cfg = config(data)
    print(SIZES,cfg['checkpoints'],cfg['stimuli'],cfg['pairs'],cfg['turns'])
    if args.phase!='check':
        out = args.out.resolve()
        if out.is_relative_to(pair.BASE) or out.is_relative_to(pair.ROOT/'results'):
            parser.error('Choose a new private run directory')
        out.mkdir(parents=True,exist_ok=True)
        with (out/'lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            if args.phase=='generate':
                generate(out,data,cfg,args.workers)
            verify(out,data,cfg)
