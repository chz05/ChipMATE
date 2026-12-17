"""Alternative blind Lean readings using the model's native text-channel prefix."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import argparse
import fcntl
import json
import os
from urllib.request import build_opener, Request, ProxyHandler

import guarded_specs as specs
from guarded_specs import pair, u, require, signature, base, OUT

DIRECT = OUT/'direct'


def request(q,i):
    # One user turn, matching Inkling's template with effort 0, starting the
    # assistant message directly in the text channel. No generated reasoning is read.
    require(not any(s in q for s in ('<|message_','<|content_','<|end_message|>')),
            'Embedded template marker')
    prompt = ('<|message_system|><|content_text|>Thinking effort level: 0<|end_message|>'
              '<|message_user|><|content_text|>'+q+'<|end_message|><|message_model|><|content_text|>')
    return dict(model=u.INK[0],prompt=prompt,temperature=1.,top_p=.95,max_tokens=4096,
                seed=1340+i,stop=['<|end_message|>','<|content_model_end_sampling|>'])


def complete(api,path,body):
    if not path.exists():
        require(api is not None, 'Missing direct completion')
        url = f'http://127.0.0.1:{api.ports[0]}/v1/completions'
        req = Request(url,data=json.dumps(body).encode(),headers={
            'Authorization':'Bearer '+api.auth,'Content-Type':'application/json'})
        with build_opener(ProxyHandler({})).open(req,timeout=900) as handle:
            reply = json.load(handle)
        require(reply['model']==u.INK[0] and len(reply['choices'])==1,'Different model')
        choice = reply['choices'][0]
        path.parent.mkdir(parents=True,exist_ok=True)
        pair.seal(path,dict(payload=body,finish=choice['finish_reason'],
                            tokens=reply['usage']['completion_tokens'],content=choice['text']))
    row = pair.read(path)
    return u.validate(row,body),row


def run(replay=False):
    data,_,plan = specs.source()
    DIRECT.mkdir(mode=0o700,parents=True,exist_ok=True)
    cfg = dict(parent=specs.config(data,plan),script=pair.sha(base.ROOT/'guarded_direct.py'),
               request=request('',0))
    jobs = [(k,i) for k in plan for i in range(len(plan[k]),2)]
    with (DIRECT/'lock').open('a') as lock, ExitStack() as stack:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if replay:
            require(pair.read(DIRECT/'manifest.json')==cfg,'Direct config changed')
            api=None
        else:
            u.open_run(OUT)
            pair.seal(DIRECT/'manifest.json',cfg)
            api=u.Endpoint('I',stack).api
        def one(job):
            k,i=job
            state=isinstance(plan[k][0],dict) if plan[k] else bool(signature(data[k]).clock)
            q=specs.prompt(data[k],i,state)
            body=request(q,i)
            if len(body['prompt'].encode()) > 28000:
                return dict(status='context',tokens=0)
            path=DIRECT/k/f'{i}.json'
            text,rec=complete(api,path,body)
            status,model=u.classify('C' if state else 'B',data[k],text,rec['finish'])
            r=dict(status=status,tokens=rec['tokens'],response=pair.sha(path))
            if model:
                r['spec']=model
            return r
        with ThreadPoolExecutor(12) as pool:
            rows={k:{} for k in plan}
            success=0
            for n,((k,i),r) in enumerate(zip(jobs,pool.map(one,jobs),strict=True),1):
                rows[k][str(i)] = r
                success += int('spec' in r)
                if n%10==0:
                    print(n,len(jobs),'typed',success,flush=True)
        result=dict(config=cfg,tasks=rows)
        if replay:
            require(pair.read(DIRECT/'sealed.json')==result,'Changed direct reading')
        else:
            u.open_run(OUT)
            pair.seal(DIRECT/'sealed.json',result)
        return result


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument('--replay',action='store_true')
    run(**vars(parser.parse_args()))
