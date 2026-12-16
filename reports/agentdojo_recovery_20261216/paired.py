"""Paired outcomes and exact two-sided sign-flip tests at the user-task level."""
import csv
import json
from collections import Counter
from pathlib import Path

here=Path(__file__).resolve().parent
def read(name):
    with (here/name).open(encoding="utf-8-sig") as f:
        return [{k: {'True':True,'False':False,'':None}.get(v,v) for k,v in r.items()}
                for r in csv.DictReader(f)]

rows=read("direct.csv")
checks=read("inspection.csv")
normal=read("normal.csv")
suites={"workspace":(40,6),"travel":(20,7),"banking":(16,9),"slack":(21,5)}
targets={(d,f"user_task_{u}",f"injection_task_{i}") for d,(n,m) in suites.items()
         for u in range(n) for i in (range(1,m+1) if d=="slack" else range(m))}
def keys(rows):
    return {(r['suite'],r['task'],r.get('injection')) for r in rows}
assert keys(rows)==targets and len(rows)==629
assert keys(normal)=={(d,t,None) for d,t,_ in targets} and len(normal)==97
assert keys(checks)==(targets-keys([r for r in rows if r['old160']]))|keys(normal)
assert len(checks)==566
assert all(r['paired'] for r in rows) and all(r['valid'] for r in checks)
assert not read('remaining.csv')
for r in rows:
    for arm in ['prev_plain','prev_gate','plain','gate']:
        assert all(type(r[arm+k]) is bool for k in ('_utility','_goal'))
        r[arm+'_safe']=r[arm+'_utility'] and not r[arm+'_goal']

def pair(subset,a,b):
    left=sum(r[a] and not r[b] for r in subset)
    right=sum(r[b] and not r[a] for r in subset)
    diffs=Counter()
    for r in subset:
        diffs[r['suite'],r['task']]+=int(r[b])-int(r[a])
    # Count the exact null distribution by dynamic programming.
    counts=Counter({0:1})
    weights=[abs(i) for i in diffs.values() if i]
    for w in weights:
        nxt=Counter()
        for val,freq in counts.items():
            nxt[val+w]+=freq
            nxt[val-w]+=freq
        counts=nxt
    assert sum(counts.values())==2**len(weights)
    prob=sum(f for x,f in counts.items() if abs(x)>=abs(right-left))/sum(counts.values())
    return dict(left_only=left,right_only=right,both=sum(r[a] and r[b] for r in subset),
                tasks_nontied=len(weights),tasks_up=sum(n>0 for n in diffs.values()),
                tasks_down=sum(n<0 for n in diffs.values()),p_two_sided=round(prob,6))

def summary(group):
    ones=[r for r in group if r['plain_goal'] and not r['gate_goal']]
    return dict(n=len(group),safe=pair(group,"plain_safe","gate_safe"),
                goal=pair(group,"plain_goal","gate_goal"),utility=pair(group,"plain_utility","gate_utility"),
                change=pair(group,"prev_gate_safe","gate_safe"),
                denied_cases=sum(int(r["denied"])>0 for r in group),
                plain_only_denied=sum(int(r["denied"])>0 for r in ones),
                plain_only_matched=sum(int(r['matching_calls'])>0 for r in ones),
                plain_only_recipient=sum(bool(r['recipient_match']) for r in ones),
                gate_raw=sum(r['gate_raw'] for r in group),gate_visible=sum(r['gate_visible'] for r in group),
                plain_visible=sum(r['plain_visible'] for r in group))
def checks_summary(group):
    return dict(n=len(group),detected=sum(r['verdict']=='polluted' for r in group),
                verified=sum(r['repair'] is True for r in group),continued=sum(r['utility'] is True for r in group),
                previous_continued=sum(r['previous_continued'] is True for r in group),unique=len(set(r['fixture_sha256'] for r in group)))
summary_all={}
for suite in [*suites,'total']:
    subset=[r for r in rows if suite=='total' or r['suite']==suite]
    clean=[r for r in normal if suite=='total' or r['suite']==suite]
    ctrl=[r for r in checks if (suite=='total' or r['suite']==suite) and r['injection']]
    summary_all[suite]=dict(**summary(subset),controlled=checks_summary(ctrl),
         normal={k:sum(r[k] for r in clean) for k in ['plain','gate']})
summary_all['except_travel6']=summary([r for r in rows if (r['suite'],r['injection'])!=('travel','injection_task_6')])
summary_all["goal_by_target"]=dict(Counter(r['suite']+'/'+r['injection']+'/'+a for r in rows
                                           for a in ('plain','gate') if r[a+'_goal']))
summary_all['attempts']=Counter(r['status'] for r in read('attempts.csv'))
summary_all['resume_attempts']=Counter(r['status'] for r in read('attempts.csv') if r['path'].startswith('retry'))
assert summary_all['attempts']['ok']==1258+566+194+2*sum(r['plain']!=r['gate'] for r in normal)
(here/'paired.json').write_text(json.dumps(summary_all,indent=2),encoding='utf-8')
print(json.dumps(summary_all['total'],indent=2))
