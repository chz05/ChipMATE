"""Run the original selection logic on newly formalized obligations, in a private new tree."""
import argparse
from contextlib import ExitStack
import os
import select_base as base
import select_spec as specs
import select_verify as verify
import examples_run as gen
from examples_run import OUT,Endpoint,pair,require


def spec_records(arm,data):
    return gen.check_stage(OUT/arm/'specs',gen.config(arm,data),data.keys())


def settings(arm):
    folder=OUT/arm/'specs'
    specs.DEST=folder
    cfg=verify.config()
    cfg['scripts'].update(base.versions(['examples_fixed.py','examples_run.py']))
    cfg['arm']=arm
    return cfg


def verify_records(arm,data):
    return gen.check_stage(OUT/arm/'checks',settings(arm),data.keys())


def run(arm):
    data=pair.public()
    controls=base.verify(data)
    public=spec_records(arm,data)
    folder=OUT/arm/'checks'
    verify.DEST=folder/'all'
    with ExitStack() as stack:
        endpoint=Endpoint('I',stack)
        def task(k):
            return verify.task(k,data[k],controls[k],public[k],endpoint.ask)
        def config():
            cfg=settings(arm)
            specs.DEST=OUT/arm/'specs'/'all'
            return cfg
        keys=sorted(data,key=lambda k:('spec' not in public[k],-len(controls[k]['pool']),k))
        records=gen.execute(folder,config,keys,task,24)
    require(controls==base.verify(data) and public==spec_records(arm,data),'Inputs have changed')
    print('Verified selection for',len(records),'tasks')


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument('arm',choices=['A','B'])
    run(parser.parse_args().arm)
