import sqlite3, json, re, sys, math
from collections import defaultdict, deque
from datetime import date
import pandas as pd, numpy as np
sys.path.insert(0,'/home/claude/tennis-repo')
from scraper import elo as E
con=sqlite3.connect('/tmp/combined.db')
START=1500.0
SURF=E.SURF
odds={}
for mid,raw in con.execute("select match_id,odds from match_odds where odds is not null and odds!='{}'"):
    try: odds[mid]=json.loads(raw)
    except Exception: pass
age=dict(con.execute("select player_id,age from players"))
nat=dict(con.execute("select player_id,nationality from players"))
# per match hold/break from games
hb={}
for mid,sv,rt,won,n in con.execute("select match_id,server_id,returner_id,sum(server_won),count(*) from games where coalesce(tiebreak,0)=0 and server_won is not null group by 1,2,3"):
    hb[(mid,sv)]=(won,n)
def d2o(s):
    try: return date.fromisoformat(s[:10]).toordinal()
    except Exception: return None
q="""SELECT m.match_id, COALESCE(l.match_date, t.start_date) AS day, t.start_date, t.surface, t.indoor_outdoor, m.winner_id, m.p1_id, m.p2_id,
 m.tournament_key, m.draw, m.round, m.round_name, m.result_note, m.score, t.category, t.nation, m.p1_seed, m.p1_entry, m.p2_seed, m.p2_entry, t.name
 FROM matches m JOIN tournaments t USING(tournament_key) LEFT JOIN match_links l USING(match_id)
 WHERE m.status='PC' AND m.winner_id IS NOT NULL AND m.p1_id IS NOT NULL AND m.p2_id IS NOT NULL AND t.start_date IS NOT NULL AND t.start_date!=''
 ORDER BY t.start_date, m.draw DESC, m.round, day"""
R=defaultdict(lambda: {"all":START,"n":0})
S=defaultdict(lambda: {"last":None,"hist":deque(maxlen=10),"days":deque(maxlen=40),"lastg":None,"last3":None,"lastwon":None,"lastkey":None,
                       "hb":deque(maxlen=60),"streak":0,"tb":[0,0],"three":deque(maxlen=20),"g":deque(maxlen=20)})
rows=[]
for (mid,day,tstart,surf,io,w,p1,p2,key,draw,rnd,rname,note,score,cat,tnat,s1,e1,s2,e2,tname) in con.execute(q):
    if w not in (p1,p2): continue
    label=f"Indoor {surf}" if io=="Indoor" and surf in ("Hard","Clay") else surf
    s=SURF.get(label)
    do=d2o(day) or d2o(tstart)
    sets=re.findall(r"(\d+)-(\d+)", re.sub(r"\(\d+\)","",score or ""))
    sets=[(int(a),int(b)) for a,b in sets]
    ret = note in ("RET","DEF") ; wo = note in ("WO","W/O")
    games=sum((1 if max(a,b)>=10 else a+b) for a,b in sets) if sets else None
    nsets=len(sets)
    o=odds.get(mid)
    if o and not wo:
        A,B=R[p1],R[p2]; X,Y=S[p1],S[p2]
        def feat(P,Z,pid):
            days=[d for d in Z["days"] if do and d is not None]
            hbl=[h for h in Z["hb"] if h[0]==s] if s else list(Z["hb"])
            sv=sum(h[2] for h in hbl); svw=sum(h[1] for h in hbl); rt=sum(h[4] for h in hbl); rtw=sum(h[3] for h in hbl)
            return dict(elo=P["all"],elos=P.get(s,START) if s else P["all"],n=P["n"],ns=P.get("n_"+s,0) if s else P["n"],
                rest=(do-Z["last"]) if (do and Z["last"]) else None,
                m7=sum(1 for d in days if 0<do-d<=7), m14=sum(1 for d in days if 0<do-d<=14), m30=sum(1 for d in days if 0<do-d<=30),
                lastg=Z["lastg"] if Z["lastkey"]==key else None, last3=Z["last3"] if Z["lastkey"]==key else None,
                prevwon=Z["lastwon"], f10=(sum(Z["hist"])/len(Z["hist"])) if len(Z["hist"])>=5 else None, streak=Z["streak"],
                hold=(svw/sv) if sv>=60 else None, brk=(rtw/rt) if rt>=60 else None,
                three=(sum(Z["three"])/len(Z["three"])) if len(Z["three"])>=8 else None,
                avg_g=(sum(Z["g"])/len(Z["g"])) if len(Z["g"])>=8 else None,
                age=age.get(pid), home=int(bool(tnat) and nat.get(pid)==tnat))
        f1,f2=feat(A,X,p1),feat(B,Y,p2)
        ml=o.get("ml") or {}; tt=o.get("tot") or {}
        row=dict(mid=mid,day=day,year=int((tstart or "0000")[:4]),key=key,lvl=key[0],cat=cat,surf=s,draw=draw,rnd=rnd,rname=rname,tname=tname,
                 ret=int(ret),p1won=int(w==p1),games=games,nsets=nsets,score=score,
                 c1=(ml.get("c") or [None,None])[0],c2=(ml.get("c") or [None,None])[1],
                 o1=(ml.get("o") or [None,None])[0],o2=(ml.get("o") or [None,None])[1],mlbook=ml.get("book") or "Pinnacle",src=o.get("src"),
                 tl=(tt.get("c") or [None]*3)[0],to=(tt.get("c") or [None]*3)[1],tu=(tt.get("c") or [None]*3)[2],
                 otl=(tt.get("o") or [None]*3)[0],oto=(tt.get("o") or [None]*3)[1],otu=(tt.get("o") or [None]*3)[2],totbook=tt.get("book") or ("Pinnacle" if tt else None),
                 s1=s1,e1=e1,s2=s2,e2=e2)
        for k,v in f1.items(): row["a_"+k]=v
        for k,v in f2.items(): row["b_"+k]=v
        rows.append(row)
    # ---- update state
    if wo: continue
    l=p2 if w==p1 else p1
    if not ret:
        A,B=R[w],R[l]
        ea=E.expect(A["all"],B["all"])
        ka,kb=E.k(A["n"]),E.k(B["n"])
        if s:
            sa,sb=A.get(s,START),B.get(s,START); es=E.expect(sa,sb)
            A[s]=sa+E.k(A.get("n_"+s,0))*(1-es); B[s]=sb-E.k(B.get("n_"+s,0))*(1-es)
            A["n_"+s]=A.get("n_"+s,0)+1; B["n_"+s]=B.get("n_"+s,0)+1
        A["all"]+=ka*(1-ea); B["all"]-=kb*(1-ea); A["n"]+=1; B["n"]+=1
    for pid,won in ((w,1),(l,0)):
        Z=S[pid]; Z["last"]=do; Z["days"].append(do); Z["hist"].append(won); Z["lastg"]=games; Z["last3"]=int(nsets>=3); Z["lastwon"]=won; Z["lastkey"]=key
        Z["streak"]=(Z["streak"]+1 if Z["streak"]>=0 else 1) if won else (Z["streak"]-1 if Z["streak"]<=0 else -1)
        if not ret and games:
            Z["three"].append(int(nsets>=3)); Z["g"].append(games)
        opp=l if pid==w else w
        a=hb.get((mid,pid)); b=hb.get((mid,opp))
        if a and b: Z["hb"].append((s,a[0],a[1],b[1]-b[0],b[1]))
df=pd.DataFrame(rows)
df.to_pickle('/tmp/sys/df.pkl')
print(len(df)); print(df.groupby(['year','lvl']).size().unstack().fillna(0).astype(int))
print(df.cat.value_counts().head(30))
