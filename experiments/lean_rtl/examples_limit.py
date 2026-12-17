"""Separate, preselected token-cap diagnostic. No candidate access or policy changes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
import os
import examples_state as state
from examples_run import OUT, Endpoint, pair, payload, validate, require, open_run
from select_import import signature

DEST=OUT/'limit_probe'
LIMIT=8192


def sample(data):
    result=[]
    for suite in ['vev2','rtllm','chipbench','cvdp']:
        keys=(k for k in data if k.startswith(suite+'/') and signature(data[k]).clock)
        result+=sorted(keys,key=lambda k:sha256(('state-cap-v1/'+k).encode()).hexdigest())[:10]
    require(len(result)==40,'Incomplete public sample')
    return result


def classify(item,raw,limit):
    sig=signature(item)
    prompt=state.prompt(item,sig,0)
    answer=validate(raw,payload('I',prompt,830,limit))
    if 'UNSUPPORTED' in answer:
        return 'unsupported'
    try:
        state.parse(sig,answer)
    except ValueError:
        return 'limit' if raw['finish']=='length' else 'invalid'
    return 'typed'


def run():
    data=pair.public()
    keys=sample(data)
    open_run(OUT)
    DEST.mkdir(exist_ok=True)
    pair.seal(DEST/'manifest.json',dict(questions=keys,limit=LIMIT,seed=830,
              script=pair.sha(Path(__file__))))
    with ExitStack() as stack:
        endpoint=Endpoint('I',stack)
        def job(key):
            item=data[key]
            dst=DEST/key/'probe.json'
            endpoint.ask(dst,state.prompt(item,signature(item),0),830,LIMIT)
            raw=pair.read(dst)
            return dict(status=classify(item,raw,LIMIT),finish=raw['finish'],sha=pair.sha(dst))
        with ThreadPoolExecutor(40) as pool:
            results=dict(zip(keys,pool.map(job,keys),strict=True))
    open_run(OUT)
    pair.seal(DEST/'sealed.json',dict(manifest=pair.sha(DEST/'manifest.json'),tasks=results))
    print('Independent cap probe complete',len(results))


if __name__=='__main__':
    os.umask(0o077)
    run()
