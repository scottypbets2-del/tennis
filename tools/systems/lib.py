import pandas as pd, numpy as np
df=pd.read_pickle('/tmp/sys/df.pkl')
df=df[(df.ret==0)&df.c1.notna()&df.c2.notna()&(df.c1>1)&(df.c2>1)].copy()
df['over']=1/df.c1+1/df.c2
df=df[(df.over>0.98)&(df.over<1.15)]
df['p1']=(1/df.c1)/df.over
LV={'A':'ATP','T':'WTA','C':'Chall','M':'ITF M','W':'ITF W'}
df['L']=df.lvl.map(LV)
df.loc[(df.lvl=='T')&(df.cat=='WTA125'),'L']='WTA125'
def long(d):
    a=d.copy(); b=d.copy()
    ren={}
    for c in d.columns:
        if c.startswith('a_'): ren[c]='x_'+c[2:]
        if c.startswith('b_'): ren[c]='y_'+c[2:]
    a=a.rename(columns=ren); a['k']=a.c1; a['ko']=a.o1; a['p']=a.p1; a['won']=a.p1won; a['seed']=a.s1; a['entry']=a.e1; a['oseed']=a.s2; a['oentry']=a.e2; a['side']=1
    ren2={}
    for c in d.columns:
        if c.startswith('a_'): ren2[c]='y_'+c[2:]
        if c.startswith('b_'): ren2[c]='x_'+c[2:]
    b=b.rename(columns=ren2); b['k']=b.c2; b['ko']=b.o2; b['p']=1-b.p1; b['won']=1-b.p1won; b['seed']=b.s2; b['entry']=b.e2; b['oseed']=b.s1; b['oentry']=b.e1; b['side']=2
    return pd.concat([a,b],ignore_index=True)
def roi(x, price='k'):
    n=len(x)
    if n==0: return dict(n=0)
    pnl=np.where(x.won==1, x[price]-1, -1.0)
    m=pnl.mean(); sd=pnl.std(ddof=1) if n>1 else 0
    return dict(n=n, win=round(100*x.won.mean(),1), exp=round(100*x.p.mean(),1), roi=round(100*m,1), t=round(m/(sd/np.sqrt(n)),2) if sd else 0, units=round(pnl.sum(),1))
def show(name, x, price='k'):
    tr=x[x.year<=2023]; te=x[x.year>=2024]
    a,b=roi(tr,price),roi(te,price)
    print(f"{name:52} TRAIN n={a.get('n',0):6} roi={a.get('roi','-'):>6} t={a.get('t','-'):>5} | TEST n={b.get('n',0):6} win={b.get('win','-')} exp={b.get('exp','-')} roi={b.get('roi','-'):>6} t={b.get('t','-'):>5} u={b.get('units','-')}")
