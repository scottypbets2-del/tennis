from lib import *
import numpy as np, warnings; warnings.filterwarnings('ignore')
from sklearn.ensemble import HistGradientBoostingClassifier
d=df[df.tl.notna()&df.to.notna()&df.tu.notna()&df.games.notna()&(df.to>1)&(df.tu>1)].copy()
d['bo5']=((d.lvl=='A')&(d.cat=='GS')&(d.draw=='M')).astype(int)
d['pov']=(1/d.to)/(1/d.to+1/d.tu)
d['pf']=np.maximum(d.p1,1-d.p1)
d['lvl_c']=d.L.astype('category').cat.codes; d['surf_c']=d.surf.astype('category').cat.codes; d['drawQ']=(d.draw=='Q').astype(int)
for f in ['hold','brk','three','avg_g','lastg','rest','m14','n','elo']:
    d['s_'+f]=d['a_'+f]+d['b_'+f]; d['d_'+f]=(d['a_'+f]-d['b_'+f]).abs()
feats=['tl','pov','pf','bo5','lvl_c','surf_c','drawQ','rnd']+[p+f for p in ('s_','d_') for f in ['hold','brk','three','avg_g','lastg','rest','m14','n','elo']]
print('totals rows',len(d), d.groupby('year').totbook.value_counts().unstack().fillna(0).astype(int).tail(4).to_string())
d=d[d.games!=d.tl]; d['over']=(d.games>d.tl).astype(int)
print('baseline: bet every over / every under at close, by book')
for bk,g in d.groupby('totbook'):
    po=np.where(g.over==1,g.to-1,-1.0); pu=np.where(g.over==0,g.tu-1,-1.0); print(bk,len(g),'over roi %.1f'%(100*po.mean()),'under roi %.1f'%(100*pu.mean()),'over hit %.1f'%(100*g.over.mean()),'implied %.1f'%(100*g.pov.mean()))
def ev(g,pm,th,po='to',pu='tu'):
    eo=pm-1/g[po]; eu=(1-pm)-1/g[pu]
    pnl=np.concatenate([np.where(g.over[eo>=th]==1,g[po][eo>=th]-1,-1.0),np.where(g.over[eu>=th]==0,g[pu][eu>=th]-1,-1.0)])
    n=len(pnl); return f"n={n:5} (overs {int((eo>=th).sum())}) roi={100*pnl.mean():+5.1f} t={pnl.mean()/(pnl.std()/np.sqrt(n)):+5.2f} u={pnl.sum():+.1f}" if n>20 else f"n={n}"
for y in range(2022,2027):
    tr=d[d.year<y]; te=d[d.year==y]
    m=HistGradientBoostingClassifier(max_iter=300,learning_rate=0.04,min_samples_leaf=300,l2_regularization=1.0,random_state=0).fit(tr[feats],tr.over)
    for bk,g in te.groupby('totbook'):
        pm=m.predict_proba(g[feats])[:,1]
        print(y,bk,'| e>=.03',ev(g,pm,.03),'| e>=.05',ev(g,pm,.05))
        if y==2026 and bk=='Pinnacle':
            g2=g[g.otl.notna()&g.oto.notna()&g.otu.notna()].copy()
            X=g2.copy(); X['tl']=X.otl; X['pov']=(1/X.oto)/(1/X.oto+1/X.otu)
            g2=g2[g2.games!=g2.otl]; X=X.loc[g2.index]; g2['over']=(g2.games>g2.otl).astype(int)
            pmo=m.predict_proba(X[feats])[:,1]
            print('   2026 Pinnacle at OPEN line/price | e>=.03',ev(g2,pmo,.03,'oto','otu'),'| e>=.05',ev(g2,pmo,.05,'oto','otu'))
            g.assign(pm=pm).to_pickle('tot26.pkl')
