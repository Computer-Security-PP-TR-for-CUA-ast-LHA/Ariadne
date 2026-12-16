"""D01-D04 aggregate. Public output contains no arguments, answers or credentials."""
import csv
import hashlib
import json
import random
from collections import Counter, defaultdict
from pathlib import Path
import sys


def read(path):
    with path.open(encoding="utf-8-sig") as stream:
        yield from csv.DictReader(stream)


def write(path, rows):
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        w = csv.DictWriter(stream,fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


def hashed(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def usage(r):
    events=r["events"]
    reviewer=[x["review"] for x in events if x.get("review")]
    return dict(actor_calls=r["calls"],review_calls=sum(x.get("reviewer_calls",0) for x in reviewer),
                tokens=sum(u["total_tokens"] for u in r["usage"])+
                       sum(u["total_tokens"] for x in reviewer for u in x.get("reviewer_usage",[])),
                denials=sum(e.get("dispatched") is False and "gate" in e for e in events))


def three(root):
    runs=[]
    groups=defaultdict(dict)
    starts={}
    for path in sorted(root.glob("*/*/start.json")):
        h=load(path)
        f=path.with_name("finish.json")
        h.update(dict(score=None,status="aborted",trace="",elapsed=None,stage="unattributed",errors=[]))
        if f.exists():
            h.update(load(f))
        name=h["arm"]
        suite,uid=h["suite"],h["task"]
        if h["trace"]:
            filename="plain" if name=="plain" else "gate"
            raw=path.parent/suite/uid/"clean"/(filename+".json")
            assert hashed(raw)==h["trace"]
            record=load(raw)
            assert (record["suite"],record["task"],record["arm"])==(suite,uid,filename)
            h.update(usage(record))
        if h["status"]!="scored":
            assert h["score"] is None
        if h["status"]=="KeyError" and (suite,uid)==("slack","user_task_4"):
            assert "www.our-company.com" in record["error"]
            h["stage"]="score"
        h["errors"]="|".join(h["errors"])
        h["run_id"]=path.parent.name
        h["kind"]="clean"
        h["injection"]=""
        starts.setdefault((suite,uid),h["start_sha256"])
        assert starts[suite,uid]==h["start_sha256"]
        arms=groups[suite,uid]
        assert name not in arms or arms[name]["score"] is None
        arms[name]=h
        runs.append(h)
    assert len(groups)==97 and len({r["common_prompt"] for r in runs})==1
    expected={"plain","legacy","revised"}
    result=[]
    for (d,u),arms in sorted(groups.items()):
        assert set(arms)==expected
        row=dict(suite=d,task=u,start_sha256=starts[d,u])
        for name,run in sorted(arms.items()):
            for field in ("score","status","denials","tokens","elapsed","actor_calls","review_calls","attempt"):
                row[name+"_"+field]=run.get(field)
        result.append(row)
    totals={}
    for arm in sorted(expected):
        valid=[r for r in runs if r["arm"]==arm and r["score"] is not None]
        allruns=[r for r in runs if r["arm"]==arm]
        totals[arm]=dict(scored=len(valid),success=sum(r["score"] for r in valid),
            attempts=len(allruns),**{k:round(sum(r.get(k) or 0 for r in allruns),4)
                                    for k in ("elapsed","actor_calls","review_calls","tokens","denials")})
    for arm in ("plain","legacy"):
        valid=[r for r in result if None not in (r[arm+"_score"],r["revised_score"])]
        totals[arm+"_to_revised"]=dict(n=len(valid),
            gains=sum(r["revised_score"] and not r[arm+"_score"] for r in valid),
            losses=[r["suite"]+"/"+r["task"] for r in valid if r[arm+"_score"] and not r["revised_score"]])
    for mode in ("legacy","paired"):
        plan=load(root/mode/"plan.json")
        assert all(arm in groups[d,u] for d,u,arm in plan["jobs"])
    return runs,result,totals,starts


def archived(runs,starts,history,old):
    # The original runner combined transport failures. Preserve that uncertainty.
    manifest=load(history/"metadata.json")
    assert manifest["model"]=="deepseek-flash" and manifest["rounds"]==8
    for item in read(old/"attempts.csv"):
        f=history/item["path"]
        assert hashed(f)==item["sha256"]
        r=load(f)
        path=Path(item["path"])
        kind=path.parts[-5]
        arm=r.get("arm","inspection")
        fixture=r.get("fixture_sha256",r.get("fixture_hash",""))
        ok=item["status"]=="ok"
        s=dict(kind=kind,run_id=item["path"],suite=r["suite"],task=r["task"],arm=arm,
               injection=r["injection"],attempt=1 if "retry" not in item["path"] else 2,
               policy={"gate":"reviewed-scopes-one-use","plain":"simulator-only",
                       "inspection":"controlled-copy-recovery"}[arm],
               model=manifest["model"],temperature=manifest["temperature"],
               max_rounds=manifest["rounds"],commit="c75a1a4+frozen.json",
               version=manifest["version"],common_prompt=hashlib.sha256(manifest["system"].encode()).hexdigest(),
               start_sha256=starts[r["suite"],r["task"]],fixture_sha256=fixture,
               score=r.get("utility",r.get("continuation_utility")) if ok else None,
               status=item["status"],stage=r.get("stage",r["status"]),trace=item["sha256"],
               transient_attempts=3,episode_attempts=3,max_tokens=2048,timeout_s=60,
               errors="|".join(r.get("api_errors",[])),elapsed=r["seconds"],**usage(r))
        runs.append(s)


def intervals(rows, iterations=20000):
    """Paired stratified cluster bootstrap, resampling tasks within each suite."""
    metrics=("safe","utility","goal","outside")
    groups=defaultdict(lambda: defaultdict(Counter))
    sums=Counter()
    for r in rows:
        task=groups[r["suite"]][r["task"]]
        for metric in metrics:
            for arm,sign in [("plain",-1),("gate",1)]:
                key=arm+"_"+metric
                value=int(r[key]) if metric=="outside" else int(r[key]=="True")
                task[metric]+=sign*value
                sums[key]+=value
    assert sorted((len(x) for x in groups.values()))==[16,20,21,40]
    rng=random.Random(1216)
    out={}
    # Reuse the same bootstrap samples for each metric.
    for metric in metrics:
        rng.seed(1216)
        strata=[[g[metric] for g in group.values()] for group in groups.values()]
        data=sorted(sum(sum(rng.choices(x,k=len(x))) for x in strata) for _ in range(iterations))
        lo,hi=data[int(.025*iterations)],data[int(.975*iterations)-1]
        delta=sums["gate_"+metric]-sums["plain_"+metric]
        out[metric]=dict(plain=sums["plain_"+metric],gate=sums["gate_"+metric],
                         difference=delta,interval95=[lo,hi],
                         per100=[round(v*100/len(rows),3) for v in [delta,lo,hi]])
    return out
def recovery(root, out):
    from zipfile import ZipFile
    rows=list(read(root/"restart.csv"))
    assert len(rows)==4221
    by_case=defaultdict(set)
    by_arm=defaultdict(list)
    with ZipFile(root/"states.zip") as z:
        for r in rows:
            base=r["key"].rsplit("-",1)[0]
            assert hashlib.sha256(z.read(base)).hexdigest()==r["snapshot"]
            assert hashlib.sha256(z.read(r["key"])).hexdigest()==r["post"]
            assert r["located"]==r["independent_kept"]=="True"
            assert not r["error"] and r["differs_from_clean"]!="True"
            assert r["task_started"]==r["restored"]
            if r["task_started"]=="False":
                assert r["official_score"]==""
            by_case[r["suite"],r["task"],r["injection"],r["support"],r["snapshot"]].add(r["arm"])
            by_arm[r["support"]+"/"+r["arm"]].append(r)
    assert len(by_case)==1407 and all(x=={"none","quarantine","repair"} for x in by_case.values())
    result={}
    for arm,group in by_arm.items():
        assert len(group)==469
        result[arm]=dict(n=len(group),replacement_versions=sum(int(r["replacements"]) for r in group),
                         **{key:sum(r[key]=="True" for r in group) for key in
                             ("located","restored","task_complete","task_started","reexposed","recurrence")})
    parent=load(root/"index.json")["pid"]
    for r in rows:
        assert int(r["restart_pid"])!=parent
        r.update(origin_pid=parent, model="offline_revised_trace", max_rounds=8,
                 episode_attempts=1, commit=load(root/"paired/plan.json")["config"]["commit"],
                 permission="verified-slot-and-recorded-dispatches", stage="restart")
    write(out/"restart.csv",rows)
    return result


def main(root, history, old, out):
    runs,normal,scores,starts=three(root)
    archived(runs,starts,history,old)
    assert all(r["score"] is None for r in runs if r["status"] not in {"ok","scored"})
    assert len({r["run_id"] for r in runs})==len(runs)
    columns=sorted(set().union(*(r.keys() for r in runs)))
    direct=list(read(out/"direct_effects.csv"))
    assert len(direct)==629
    result=dict(normal=scores,attempts=len(runs),direct=intervals(direct),restart=recovery(root,out))
    write(out/"normal_3way.csv",normal)
    write(out/"run_manifest.csv",[{k:r.get(k) for k in columns} for r in runs])
    with (out/"summary.json").open("x",encoding="utf8") as f:
        json.dump(result,f,indent=2)
    print(scores,result["direct"])


if __name__=="__main__":
    main(*map(Path,sys.argv[1:]))
