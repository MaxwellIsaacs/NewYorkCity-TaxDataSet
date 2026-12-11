import sys; sys.path.insert(0, sys.argv[1])
from decode import fields, get, first, stop_time
fetched=int(sys.argv[3]); msg=fields(open(sys.argv[2],"rb").read())
rows=[]
for e in get(msg,2):
    tu=first(fields(e),3)
    if tu is None: continue
    t=fields(tu); td=fields(first(t,1)); trip=first(td,1).decode()
    stus=[fields(s) for s in get(t,2)]
    for k,s in enumerate(stus):
        if first(s,4,b"").decode()!="237": continue
        kind="DEP" if k==0 else ("ARR" if k==len(stus)-1 else "MID")
        ts=stop_time(s,3) or stop_time(s,2)
        if ts is None or ts<fetched: continue
        x=first(s,1005); tr=fields(x) if x else []; track=first(tr,1,b"").decode() if x else ""
        rows.append((kind,round((ts-fetched)/60),track or "·",trip))
for r in sorted(rows): print(*r)
