"""Summarize response status and gate outcomes, without prompt text or raw model replies."""
import csv,sys,json,collections,statistics,math
from pathlib import Path
def counts(rows):
    n=len(rows)
    done=[r for r in rows if r['outcome']!='incomplete']
    issues=sum(r['seed'] for r in rows)
    hit=sum(r['seed'] and r['outcome']=='hold' for r in done)
    miss=sum(r['seed'] and r['outcome']=='pass' for r in done)
    false=sum(not r['seed'] and r['outcome']=='hold' for r in done)
    passed=sum(not r['seed'] and r['outcome']=='pass' for r in done)
    times=sorted(r['seconds'] for r in rows)
    priced=[r['cost'] for r in rows if r.get('cost')!=None]
    obs=collections.Counter(r.get('error') for r in rows if r.get('error'))
    assert hit+passed+miss+false==len(done)
    assert sum(obs.values())+len(done)==n
    return dict(requests=n,valid=len(done),incomplete=n-len(done),correct=hit+passed,seeded=issues,detected=hit,missed=miss,
      unscored_seeds=issues-hit-miss,clean=n-issues,false_holds=false,clean_passed=passed,
      median_s=round(statistics.median(times),2),p95_s=round(times[math.ceil(.95*n)-1],2),measured_usage=sum('prompt' in r for r in rows),
      input_tokens=sum(r.get('prompt',0) for r in rows),output_tokens=sum(r.get('output',0) for r in rows),
      estimated_list_usd=round(sum(priced),5) if priced else None,errors=' '.join(f'{k}={v}' for k,v in sorted(obs.items())))
def summary(path):
    rows=[json.loads(line) for line in Path(path).read_text().splitlines()]
    assert len(set(r['i'] for r in rows))==len(rows)
    if not rows:return []
    common=[r for r in rows if r['role']!='privacy']
    result=[]
    for group,select in [('common',common),*[(role,[r for r in rows if r['role']==role]) for role in ['code','security','privacy']],*[(stack,[r for r in rows if r['stack']==stack and r['role']=='code']) for stack in ['python','node','java','dotnet']]]:
        if not select:continue
        result.append(dict(run=Path(path).stem,group=group,**counts(select)))
    return result
if __name__=='__main__':
    result=[item for path in sys.argv[1:] for item in summary(path)]
    out=csv.DictWriter(sys.stdout,fieldnames=list(result[0]))
    out.writeheader()
    out.writerows(result)
