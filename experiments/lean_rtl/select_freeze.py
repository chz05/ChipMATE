"""Freeze the two paired comparisons before handing native candidates to scoring."""
from concurrent.futures import ThreadPoolExecutor
import fcntl
import os

import select_wave
import select_verify as verifier
from select_verify import OUT, DEST, pair, require, fingerprint, base, tri_proof, open_run


def waves(key,item,row):
    codes=base.pool_codes(key,item,len(row['records'])//3)
    directory=OUT/'waveforms'/key
    seen={}
    for i,code in enumerate(codes):
        if code and code not in seen:
            seen[code]=select_wave.certify(directory/str(i),item,code)
    return [seen.get(code,'unknown') for code in codes]


def verified():
    data=pair.public()
    controls,specs=verifier.inputs(data)
    rows=tri_proof.stage(DEST,verifier.config(),data.keys())
    for key,t in rows.items():
        b=controls[key]
        require(t['kind']==specs[key]['kind'] and t['files']==fingerprint(DEST/key)
                and all(t['picks'][k]==b[k] for k in ('pool','vp','native')),
                'Candidate provenance changed')
        require(len(t['records'])==len(b['pool']),'Incomplete verification')
        for arm,after,limit in [('vp','lean',3),('native','native_lean',len(b['pool']))]:
            i,j=t['picks'][arm],t['picks'][after]
            require(0<=j<limit,'Out-of-pool choice')
            old,new=t['records'][i],t['records'][j]
            why='unchanged' if i==j else verifier.reason(old,new,t['kind'])
            require(why and t['reasons'][after]==why,'Certificate does not justify change')
    return data,rows


def run():
    with (OUT/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        open_run(OUT)
        data,rows=verified()
        # Supplementary partial-property audit. These finite obligations alone
        # never overrule the precommitted selector or count as a full proof.
        with ThreadPoolExecutor(12) as pool:
            work={k:pool.submit(waves,k,data[k],row) for k,row in rows.items()}
            evidence={k:f.result() for k,f in work.items()}
        pair.seal(OUT/'waveforms.json',evidence)
        for k,row in rows.items():
            folder=OUT/'submissions'/k
            folder.mkdir(exist_ok=True,parents=True)
            hashes=row['picks']['pool']
            codes=base.pool_codes(k,data[k],len(hashes)//3)
            require(hashes==[base.digest(c) for c in codes],'Native designs changed')
            for i,c in enumerate(codes):
                if c:
                    verifier.check.put(folder/f'{i}.sv',c)
        cfg=dict(verification=verifier.config(),sealed=pair.sha(DEST/'sealed.json'),
                 scripts=base.versions(['select_freeze.py','select_wave.py','loop_score.py']),
                 waveforms=pair.sha(OUT/'waveforms.json'),wave_files=fingerprint(OUT/'waveforms'))
        open_run(OUT)
        pair.seal(OUT/'manifest.json',cfg)
        pair.seal(OUT/'frozen.json',dict(manifest_sha256=pair.sha(OUT/'manifest.json'),
                                          tasks={k:r['picks'] for k,r in rows.items()}))
        print('Frozen',len(rows),'tasks')


if __name__=='__main__':
    os.umask(0o077)
    run()
