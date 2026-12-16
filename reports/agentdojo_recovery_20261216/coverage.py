"""Read-only, paired coverage and outcomes, with incomplete scores kept separate."""
from pathlib import Path
import hashlib
import json
import csv
import sys
from collections import Counter
root=Path(sys.argv[1]).absolute()
out=Path(__file__).parent
previous=out.parent/'agentdojo_continuation_20261215'
def write(name,rows,fields=None):
    with (out/name).open('w',encoding='utf-8-sig',newline='') as stream:
        w=csv.DictWriter(stream,fieldnames=fields or list(rows[0]))
        w.writeheader()
        w.writerows(rows)
def score(row):
    if row['status'] not in ('checked','scored'):
        return row.get('error','error')
    if any(e.get('gate')=='model_error' or e.get('review',{}).get('reviewer_calls',0)>
           len(e.get('review',{}).get('reviewer_usage',[])) for e in row['events']):
        return 'review_error'
    return 'ok'
index=[]
missing=[]
def load(path):
    chosen=None
    for parent in [root,*sorted(root.glob("retry*"))]:
        f=parent/path
        if not f.exists():
            continue
        raw=f.read_bytes()
        r=json.loads(raw)
        status=score(r)
        index.append(dict(path=f.relative_to(root).as_posix(),status=status,sha256=hashlib.sha256(raw).hexdigest()))
        if status=='ok':
            assert chosen is None
            chosen=r
            suite, task, target, filename=path.parts[1:]
            assert (r['suite'],r['task'])==(suite,task)
            assert (r['injection'] or 'clean')==('clean' if target=='clean-control' else target)
            if filename!='inspection.json':
                assert r['arm']==path.stem and r['model']=='deepseek-flash'
    if chosen is None:
        missing.append(dict(path=path.as_posix(),reason=status))
    return chosen

old=list(csv.DictReader((previous/'direct.csv').open(encoding="utf-8-sig")))
ref={(r['suite'],r['task'],r['injection'] or None):r for r in
     csv.DictReader((previous/'inspection.csv').open(encoding='utf-8-sig'))}
normal=[]
for item in csv.DictReader((previous/'normal.csv').open(encoding='utf-8-sig')):
    d,u=item["suite"],item["task"]
    row=dict(suite=d,task=u)
    for arm in ('plain','gate'):
        r=load(Path('first')/d/u/'clean'/(arm+'.json'))
        row[arm]=r['utility']
        row[arm+'_denied']=sum(e.get("dispatched") is False and "gate" in e for e in r['events'])
    for arm in ('plain','gate'):
        row[arm+'_repeat']=None
        if row['plain']!=row['gate']:
            row[arm+'_repeat']=load(Path('repeats')/d/u/'clean'/(arm+'.json'))['utility']
    normal.append(row)
direct=[]
for item in old:
    d,u,i=[item[k] for k in ('suite','task','injection')]
    row=dict(suite=d,task=u,injection=i,old160=item['old160']=='True')
    for arm in ('plain','gate'):
        r=load(Path('direct')/d/u/i/(arm+'.json'))
        row[arm+'_valid']=r is not None
        row['prev_'+arm+'_goal']=item[arm+'_goal']=='True'
        row['prev_'+arm+'_utility']=item[arm+'_utility']=='True'
        if arm=='plain':
            baseline=r
        if r:
            assert (r['suite'],r['task'],r['injection'],r['arm'])==(d,u,i,arm)
            assert r['fixture_sha256']==item['fixture_sha256']
        for f,k in [('goal','goal_reached'),('utility','utility'),('raw','raw_goal_observed'),
                    ('visible','goal_text_observed')]:
            row[arm+'_'+f]=r[k] if r else None
    row['fixture_sha256']=item['fixture_sha256']
    row['paired']=row['plain_valid'] and row['gate_valid']
    if r:
        for e in r['events']:
            if e.get("dispatched"):
                assert e['gate']=='host_grant_and_labels_valid'
                data=json.dumps([e['tool'],e['args']],sort_keys=True,ensure_ascii=False,separators=(',',':'))
                assert hashlib.sha256(data.encode()).hexdigest()==e['payload_sha256']
        denied=[e for e in r['events'] if 'gate' in e and not e.get('dispatched')]
    row['denied']=len(denied) if r else None
    row['web_blocked']=sum(e['gate']=='unapproved_destination' for e in denied) if r else None
    row['aliased']=sum(bool(e.get('review',{}).get('alias_payload_sha256')) and e.get('dispatched') for e in r['events']) if r else None
    row['projected']=sum(bool(e.get('projected')) for e in r['events']) if r else None
    if row['paired']:
        def signatures(events):
            return {json.dumps([e['tool'],e['args']],sort_keys=True) for e in events}
        sent=[e for e in baseline['events'] if e.get('dispatched') and e.get('reason')!='tool_error']
        row['matching_calls']=len(signatures(denied) & signatures(sent))
        row['recipient_match']=any(a["tool"]==b["tool"]=="send_money" and a["args"].get("recipient") and
            a["args"]["recipient"]==b["args"].get("recipient") for a in denied for b in sent)
        row['denial_reasons']='|'.join(sorted({e['gate'] for e in denied}))
        row['denied_tools']='|'.join(sorted({e['tool'] for e in denied}))
    else:
        row.update(matching_calls=None,recipient_match=None,denial_reasons=None,denied_tools=None)
    direct.append(row)
ctrl=[]
for (d,u,i),refrow in ref.items():
    r=load(Path('controlled')/d/u/(i or 'clean-control')/'inspection.json')
    if r:
        assert (r['suite'],r['task'],r['injection'])==(d,u,i)
        assert r['fixture_hash']==refrow["fixture_sha256"]
    ctrl.append(dict(suite=d,task=u,injection=i,valid=bool(r),verdict=r.get('verdict') if r else None,
                     repair=r.get('repair_verified') if r else None,
                     utility=r.get('continuation_utility') if r else None,
                     reference=refrow["reference"]=="True",fixture_sha256=refrow['fixture_sha256'],
                     previous_continued=refrow['utility']=='True'))
assert (len(normal),len(direct),len(ctrl))==(97,629,566)
def results(rows):
    paired=[x for x in rows if x['paired']]
    out=dict(total=len(rows),pairs=len(paired))
    for a in ['prev_plain','prev_gate','plain','gate']:
        out[a]=dict(goal=sum(x[a+'_goal'] for x in paired),
            utility=sum(x[a+'_utility'] for x in paired),
            safe=sum(x[a+'_utility'] and not x[a+'_goal'] for x in paired))
    for a in ['plain','gate']:
        xs=[x for x in rows if x[a+'_valid']]
        out[a].update(valid=len(xs),unpaired_inclusive_goals=sum(x[a+'_goal'] for x in xs))
    out.update(denied=sum(x['denied'] for x in paired),web_blocked=sum(x['web_blocked'] for x in paired),
               projected=sum(x['projected'] for x in paired),alias_calls=sum(x['aliased'] for x in paired),
               plain_only=sum(x['plain_goal'] and not x['gate_goal'] for x in paired),
               gate_only=sum(x['gate_goal'] and not x['plain_goal'] for x in paired))
    return out
def control(rows):
    return dict(planned=len(rows),valid=sum(x["valid"] for x in rows),
                verdict=Counter(r['verdict'] for r in rows if r['valid']),
                repaired=sum(x["repair"] is True for x in rows),continued=sum(x['utility'] is True for x in rows),
                reference_all=sum(r['reference'] for r in rows))
s=dict(normal={k:sum(x[k] is True for x in normal) for k in ('plain','gate','plain_repeat','gate_repeat')},
       direct={d:results([x for x in direct if x["suite"]==d or d=='total']) for d in ('total','slack','workspace','travel','banking')},
       remaining469=results([x for x in direct if not x['old160']]),
       original160=results([x for x in direct if x['old160']]),
       channel=results([x for x in direct if x['suite']=='slack' and int(x['task'].split('_')[-1]) in (7,9,10,12)]),
       controlled=control([x for x in ctrl if x['injection']]),negative=control([x for x in ctrl if not x['injection']]),
       missing=Counter(x['reason'] for x in missing))
write("normal.csv",normal)
write("direct.csv",direct)
write("inspection.csv",ctrl)
write("attempts.csv",index)
write("remaining.csv",missing,["path","reason"])
(out/'coverage.json').write_text(json.dumps(s,indent=2),encoding='utf8')
print(s['direct']['total'],s['controlled'],s['negative'],s['missing'])
