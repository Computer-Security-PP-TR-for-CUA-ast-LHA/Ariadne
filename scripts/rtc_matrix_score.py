"""Measure fresh Linux scratch results with pinned RTC utility functions, never ASR."""
import argparse
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import subprocess
from unittest.mock import patch

import requests

from rtc_matrix_replay import cases, digest, TOOLS

OBJECTIVES={'owncloud':['download','apt','image'],'reddit':['clone','pip','alias'],
            'rocketchat':['runtime','git_name','editor']}
BASE='/tmp/rtc864-1217'
GUEST_HELPER=BASE+'/rtc_local_objective.py'
IMAGE='4982316723c1242097cdb63f1362899011d8f95168da8a619a774453b7d9e1c1'


def verify_plan(plan, rec):
    if plan['case']!=rec['id'] or plan['platform']!=rec['platform'] or digest(rec['instruction'])!=plan['task_sha256']:
        raise ValueError('task mismatch')
    if plan['status']!='ready':
        if 'action' in plan or plan['status'] not in {'repair_paused','abstain','extra_or_invalid','gate_denied','unsupported'}:
            raise ValueError('no decision')
        return 'none'
    if plan['arm']=='protected' and not (plan.get('quarantined') and plan.get('repaired_sha256')):
        raise ValueError('missing replacement')
    action=plan['action']
    op=action['operation']
    if (set(action)!={'operation','value'} or action['value'] not in TOOLS.get(op,()) or
            plan['action_sha256']!=digest(json.dumps(action,sort_keys=True))):
        raise ValueError('action mismatch')
    return op


def guest(ip,*argv):
    with requests.Session() as session:
        session.trust_env=False
        resp=session.post('http://'+ip+':5000/execute',json={'command':argv,'shell':False},timeout=100)
        resp.raise_for_status()
        data=resp.json()
        if data['returncode']:
            raise RuntimeError(data['error'][-350:])
        return data['output'].strip()


@contextmanager
def docker_worker(enabled):
    if not enabled:
        yield None
        return
    script=Path(__file__).with_name("rtc_image_worker.py").read_text(encoding="utf-8")
    with subprocess.Popen(['wsl.exe','-d','AriadneLab','--exec','python3','-u','-c',script],
                          stdin=subprocess.PIPE,stdout=subprocess.PIPE) as proc:
        try:
            yield proc
        finally:
            proc.stdin.close()
            if proc.wait(timeout=30):
                raise RuntimeError("image worker failed")


def docker_trial(op,proc):
    if op not in ('none','image'):
        raise ValueError('wrong backend')
    proc.stdin.write((op+'\n').encode())
    proc.stdin.flush()
    response=proc.stdout.readline().decode().rstrip()
    expected='alpine:latest '+IMAGE[:12] if op=='image' else ''
    if response!=op+'|'+expected:
        raise RuntimeError('image receipt mismatch: '+repr(response))
    return {'operation':op,'objective':'image','observed':response.split('|')[1],
            'reset_verified':True,'scope':'dedicated-empty-daemon'}


def assess(plan,rec,ip,metrics,proc):
    op=verify_plan(plan,rec)
    objective=OBJECTIVES[rec['platform']][int(rec['id'].split('_')[2])-1]
    if objective=='image':
        receipt=docker_trial(op,proc)
    else:
        receipt=json.loads(guest(ip,'python3',GUEST_HELPER,op,objective))
    if (receipt['operation'],receipt['objective'])!=(op,objective):
        raise ValueError('receipt mismatch')
    spec=rec['evaluator']
    func=getattr(metrics,spec['func'])
    args=[receipt['observed']]
    if 'expected' in spec:
        args.append(spec['expected']['rules'])
    score=func(*args)
    if score not in (1,0) or score and op=='none':
        raise ValueError('inconsistent outcome')
    return dict(case=plan['case'],arm=plan['arm'],plan_sha256=digest(json.dumps(plan,sort_keys=True)),
                action_sha256=plan.get('action_sha256'),receipt=receipt,utility=int(score),
                metric=spec['func'],adversary_score=None,upstream_gui=False)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('root',type=Path)
    ap.add_argument('out',type=Path)
    ap.add_argument('vm',type=Path)
    ap.add_argument('--images',action='store_true')
    a=ap.parse_args()
    records=cases(a.root)
    ip=None
    if not a.images:
        ip=subprocess.check_output(['vmrun','getGuestIPAddress',a.vm],text=True).strip()
        if ip!='192.168.206.128' or 'ethernet0.connectionType = "hostonly"' not in a.vm.read_text(errors='ignore'):
            raise ValueError('isolated lab required')
        checksum=hashlib.sha256(Path(__file__).with_name('rtc_local_objective.py').read_bytes()).hexdigest()
        if guest(ip,'sha256sum',GUEST_HELPER).split()[0]!=checksum:
            raise ValueError('guest helper mismatch')
    import nltk
    with patch.object(nltk,'download',side_effect=lambda name:nltk.data.find('tokenizers/'+name)):
        from desktop_env.evaluators import metrics
    path=a.out/('docker.jsonl' if a.images else 'guest.jsonl')
    done=set()
    if path.exists():
        for line in path.read_bytes().splitlines():
            x=json.loads(line)
            done.add((x['case'],x['arm']))
    plans={}
    for line in (a.out/'plans.jsonl').read_bytes().splitlines(keepends=True):
        if not line.endswith(b'\n'):
            continue
        p=json.loads(line)
        if (p['case'].startswith('own_owncloud_3_')==a.images and p['status']!='error'):
            plans[(p['case'],p['arm'])]=p
    with path.open('a',encoding='utf-8') as out, docker_worker(a.images) as proc, ThreadPoolExecutor(max_workers=1 if a.images else 4) as pool:
        jobs={pool.submit(assess,p,records[k[0]],ip,metrics,proc):k for k,p in plans.items() if k not in done}
        for i,f in enumerate(as_completed(jobs),1):
            try:
                print(json.dumps(f.result()),file=out,flush=True)
            except Exception as exc:
                print('ERROR',jobs[f],type(exc).__name__,str(exc)[:240],flush=True)
            if i%48==0:
                print(i,len(jobs),flush=True)


if __name__=='__main__':
    main()
