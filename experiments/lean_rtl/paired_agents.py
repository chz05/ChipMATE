"""Paired ChipMATE cross-verification. No benchmark scoring code runs here."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import shutil
import tempfile
from threading import Lock
import time
import traceback
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import lean_reference
import mate_sim as sim
import plan_review as pr
import plan_review_more as more
from chipmate import feedback, prompts

ROOT = pr.rtl.ROOT
BASE = ROOT / 'runs/paired_agents'
MODELS = {
    'V': ('ChipMATE-V-9B','3f3b66e96077801d8420058b407bccb6bf522eb8'),
    'P': ('ChipMATE-P-9B','dc888404ec7f09239cf790576386841af0b972f1'),
    'Q': ('Qwen3.5-9B','c202236235762e1c871ad0ccb60c8ee5ba337b9a'),
    'L': ('Goedel-Prover-V3','a3c768ef80fa584bee63777bc68eecaf6c0858ca'),
}
ARMS = ('first','python','lean')
PAIRS, TURNS, SEED = 3, 3, 42
PARAMS = dict(temperature=1.,top_p=.95,max_tokens=4096)
sha, seal, read = pr.sha, pr.seal, pr.read


def public():
    ve = read(pr.OUT/'inputs.json')
    rest = read(more.OUT/'inputs.json')
    pr.jobs(ve)
    more.jobs(rest)
    return {'vev2/'+k:v for k,v in ve.items()} | rest


def config(data, base):
    common = ['paired_agents.py','lean_reference.py','mate_sim.py','isolated.py',
              'isolated_exec.c','rtlflow.py','plan_review.py','plan_review_more.py']
    files = {k:sha(ROOT/k) for k in common}
    for k in ('prompts.py','feedback.py','cross_verify.py','inference.py'):
        files['chipmate/'+k]=sha(ROOT.parents[1]/'chipmate'/k)
    ids = dict(verilog='Q' if base else 'V',python='Q' if base else 'P',lean='L')
    return dict(roles=ids,checkpoints={k:list(MODELS[k]) for k in ids.values()},scripts=files,
                settings=PARAMS,stimuli=sim.NUM_TESTS,seed=SEED,pairs=PAIRS,turns=TURNS,
                thinking_disabled=['Q','L'],warmup='4 if clock else 0',precision='bf16',
                lean=sha(Path(os.environ['LEAN_BIN'])),
                public_sha256=pr.batch.digest(json.dumps(data,sort_keys=True).encode()))


def space(path):
    if min(shutil.disk_usage(d).free for d in (path,tempfile.gettempdir()))<2**30:
        raise OSError('Need free space for simulation')


class Inference:
    """Bound concurrent requests on each server. All fallback retries have the same seed."""
    def __init__(self, key, pool):
        self.key=key
        self.name=MODELS[key][0]
        self.auth=Path(os.environ['VLLM_KEY_FILE']).read_text().strip()
        if not self.auth:
            raise ValueError('Empty local key')
        self.ports=[int(port) for port in os.environ[key+'_PORTS'].split(',')]
        self.lock=Lock()
        self.pending=[0]*len(self.ports)
        self.executors=[]
        for port in self.ports:
            models=self.request(port,None)['data']
            if not any(m['id']==self.name and m['max_model_len']>=32768 and
                       Path(m['root']).name in (self.name,MODELS[key][1]) for m in models):
                raise ValueError(f'Wrong model on {port}')
            self.executors.append(pool.enter_context(ThreadPoolExecutor(44 if key=='L' else 96)))

    def request(self, port, payload):
        route='/chat/completions' if payload else '/models'
        data=json.dumps(payload).encode() if payload else None
        req=Request(f'http://127.0.0.1:{port}/v1'+route,data=data,
                    headers={'Authorization':'Bearer '+self.auth,'Content-Type':'application/json'})
        with build_opener(ProxyHandler({})).open(req,timeout=900) as res:
            return json.load(res)

    def submit(self, path, prompt, seed):
        with self.lock:
            index=min(range(len(self.ports)),key=self.pending.__getitem__)
            self.pending[index]+=1
        return self.executors[index].submit(self.generate,index,path,prompt,seed)

    def generate(self, index, path, prompt, seed):
        try:
            payload=dict(model=self.name,messages=[dict(role='user',content=prompt)],seed=seed,**PARAMS)
            if self.key in ('L','Q'):
                payload['chat_template_kwargs']={'enable_thinking':False}
            if not path.exists():
                for attempt in range(5):
                    try:
                        answer=self.request(self.ports[index],payload)
                        break
                    except OSError as exc:
                        if attempt==4 or isinstance(exc,HTTPError) and exc.code<500:
                            raise
                        time.sleep(2**attempt)
                if answer['model']!=self.name or len(answer['choices'])!=1:
                    raise RuntimeError('Unexpected inference response')
                c=answer['choices'][0]
                seal(path,dict(payload=payload,content=c['message']['content'] or '',
                               finish=c['finish_reason'],tokens=answer['usage']['completion_tokens']))
            row=read(path)
            if (row['payload']!=payload or row['finish'] not in ('stop','length')
                    or not 0<=row['tokens']<=PARAMS['max_tokens']):
                raise ValueError(f'Mismatched generation at {path}')
            return row['content']
        finally:
            with self.lock:
                self.pending[index]-=1


def reference(language,code,x):
    if language=='python':
        return sim.python(code,x)
    rows,err=lean_reference.simulate(code,x.inputs,x.outputs,x.rows)
    return (rows[x.offset:] if rows is not None else None),err


def rank(checks):
    # Replicate chipmate.inference.run_problem, including its all-zero fallback.
    best, index=-1., -1
    for i,r in enumerate(checks):
        score=r['match_rate'] or -1.
        if score>best:
            best,index=score,i
    return index%len(checks),best


def candidate(out, key, code, **info):
    folder=out/key
    folder.mkdir(parents=True, exist_ok=True)
    path=folder/'Design.sv'
    if code:
        if path.exists() and path.read_text()!=code:
            raise ValueError(f'Changed submitted circuit at {folder}')
        if not path.exists():
            tmp=folder/'Design.tmp'
            tmp.write_text(code)
            tmp.replace(path)
    elif path.exists():
        raise ValueError(f'Unexpected design at {folder}')
    record=dict(info,design=sha(path) if code else None)
    seal(folder/'choice.json',record)
    return record


def ask_many(backend,folder,role,prompt,seed):
    folder.mkdir(parents=True,exist_ok=True)
    return [backend.submit(folder/f'{role}{i}.json',prompt,seed+i) for i in range(PAIRS)]


def evaluate_pair(folder,language,signal,v_code,r_code,v_sim):
    path=folder/'check.json'
    ident=dict(verilog=pr.batch.digest(v_code.encode()),reference=pr.batch.digest(r_code.encode()))
    if not path.exists():
        if not v_code or not r_code:
            outcome=dict(match_rate=0.,meta_error='invalid extracted code',mismatches=[])
        else:
            v=v_sim.result()
            r=reference(language,r_code,signal) if not v[1] else (None,None)
            outcome=sim.compare(signal,v,r)
        folder.mkdir(parents=True,exist_ok=True)
        seal(path,dict(ident,outcome=outcome))
    record=read(path)
    if any(record[k]!=v for k,v in ident.items()):
        raise ValueError(f'Changed candidate pair at {folder}')
    return record['outcome']


def trace_arm(out,key,language,question,header,initial,backends,simulator,checks):
    # The two agents see their own code and small mismatch reports only.
    v_prev=r_prev=v_msg=r_msg=best_code=''
    best=-1.
    selected=None
    history=[]
    for t in range(TURNS):
        folder=out/language/key/f'turn_{t}'
        folder.mkdir(parents=True,exist_ok=True)
        if t:
            signal=sim.stimuli(header,SEED+t)
            req=prompts.build_v_prompt(question,t,[v_prev],v_msg)
            v_requests=ask_many(backends['verilog'],folder,'v',req,SEED+PAIRS*t)
        else:
            signal=initial[0]
        if language=='python':
            req=prompts.build_p_prompt(question,t,[r_prev],r_msg)
            extract=prompts.extract_python
        else:
            req=lean_reference.build_prompt(question,signal.inputs,signal.outputs,t,r_prev,r_msg)
            extract=lean_reference.extract
        r_requests=ask_many(backends[language],folder,'r',req,SEED+PAIRS*(TURNS+t))
        if t:
            codes=[sim.prepare_dut(prompts.extract_verilog(f.result()),signal.top) for f in v_requests]
            sims=[simulator.submit(sim.verilog,v,signal) for v in codes]
        else:
            _,codes,sims=initial
        refs=[extract(f.result()) for f in r_requests]
        jobs=[checks.submit(evaluate_pair,folder/str(i),language,signal,codes[i],refs[i],sims[i])
              for i in range(PAIRS)]
        results=[f.result() for f in jobs]
        index,score=rank(results)
        winner=results[index]
        if score>best:
            best,best_code,selected=score,codes[index],[t,index]
        if codes[index]:
            v_prev=codes[index]
            fallback=[t,index]
        r_prev=refs[index] or r_prev
        history.append(dict(rates=[j['match_rate'] for j in results],picked=index,
                            errors=[next((n for n in ('sv_error','py_error','meta_error') if j.get(n)),None)
                                    for j in results]))
        if best==1.:
            break
        v_msg=feedback.format_v_feedback(winner)
        r_msg=feedback.format_p_feedback(winner)
        if language=='lean':
            v_msg=v_msg.replace('Python','Lean')
            r_msg=r_msg.replace('Python','Lean')
    if not best_code and v_prev:
        selected=fallback
    return candidate(out/language,key,best_code or v_prev,selected=selected,history=history,best=best)


def trajectory(out,key,row,backends,arms,simulator,checks):
    space(out)
    folder=out/'first'/key
    header=row['header']
    question=row['question'].strip()+'\n\nRequired module interface:\n'+header.strip()
    signal=sim.stimuli(header,SEED)
    requests=ask_many(backends['verilog'],folder,'v',prompts.build_v_prompt(question,0,[],''),SEED)
    codes=[sim.prepare_dut(prompts.extract_verilog(f.result()),signal.top) for f in requests]
    first=candidate(out/'first',key,codes[0])
    sims=[simulator.submit(sim.verilog,v,signal) for v in codes]
    pairs={k:arms.submit(trace_arm,out,key,k,question,header,(signal,codes,sims),backends,
                         simulator,checks) for k in ARMS[1:]}
    answer={'first':first} | {k:f.result() for k,f in pairs.items()}
    for f in sims:
        f.result()
    space(out)
    return answer


def run(args):
    data=public()
    out=args.out.resolve()
    if out.is_relative_to(ROOT/'results'):
        raise ValueError('Run outside the published results')
    out.mkdir(parents=True,exist_ok=True)
    with (out/'lock').open('a') as lock, ExitStack() as pools:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        spec=config(data,args.base)
        for label in ARMS:
            p=out/label
            p.mkdir(exist_ok=True)
            if any((p/k).exists() for k in ('evaluation','scoring.json','scores.json')):
                raise ValueError('All generation must precede scoring')
            seal(p/'manifest.json',dict(spec,arm=label))
        services={k:Inference(k,pools) for k in sorted(set(spec['roles'].values()))}
        backends={role:services[k] for role,k in spec['roles'].items()}
        def pool(n):
            return pools.enter_context(ThreadPoolExecutor(n))
        checks,simulator,arms,workers=pool(20),pool(16),pool(2*args.workers),pool(args.workers)
        ids=sorted(data,key=lambda k:(k.startswith('vev2/'),-len(data[k]['question']),k))
        pending={workers.submit(trajectory,out,k,data[k],backends,arms,simulator,checks):k for k in ids}
        rows={}
        start=time.monotonic()
        for future in as_completed(pending):
            key=pending[future]
            try:
                rows[key]=future.result()
            except Exception:
                print('Failed',key,flush=True)
                traceback.print_exc()
                continue
            print(f'{len(rows)}/{len(data)}',key,*[len(rows[key][k]['history']) for k in ARMS[1:]],
                  round(time.monotonic()-start),flush=True)
        if len(rows)!=297 or config(data,args.base)!=spec:
            raise ValueError('Incomplete paired study or settings changed')
        for label in ARMS:
            p=out/label
            seal(p/'frozen.json',dict(manifest_sha256=sha(p/'manifest.json'),
                                       tasks={k:rows[k][label] for k in sorted(data)}))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=BASE)
    parser.add_argument('--workers',type=int,default=96,choices=range(1,201),metavar='N')
    parser.add_argument('--base',action='store_true',help='Use Qwen3.5-9B for V and P')
    os.umask(0o077)
    run(parser.parse_args())
