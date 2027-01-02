from lib import *
import numpy as np, warnings; warnings.filterwarnings('ignore')
from sklearn.ensemble import HistGradientBoostingClassifier
L=long(df); L=L[L.mlbook=='Pinnacle'].copy()
L['ep']=1/(1+10**(((L.y_elo+L.y_elos)/2-(L.x_elo+L.x_elos)/2)/400)); L['lp']=np.log(L.p/(1-L.p))
L=L[(L.ep-L.p).abs()<=.30]
L['isQ']=((L.entry=='Q')&(L.draw=='M')).astype(int); L['oQ']=((L.oentry=='Q')&(L.draw=='M')).astype(int)
L['seeded']=L.seed.notna().astype(int); L['oseeded']=L.oseed.notna().astype(int)
L['lvl_c']=L.L.astype('category').cat.codes; L['surf_c']=L.surf.astype('category').cat.codes; L['drawQ']=(L.draw=='Q').astype(int)
feats=['lp','ep','lvl_c','surf_c','drawQ','rnd','isQ','oQ','seeded','oseeded']+[f'{s}_{f}' for s in 'xy' for f in ['elo','elos','n','ns','rest','m7','m14','m30','lastg','last3','prevwon','f10','streak','hold','brk','three','avg_g','home']]
m=HistGradientBoostingClassifier(max_iter=300,learning_rate=0.04,max_leaf_nodes=31,min_samples_leaf=400,l2_regularization=1.0,random_state=0).fit(L[L.year<2026][feats],L[L.year<2026].won)
O=L[(L.year==2026)&L.ko.notna()].copy()
oth=np.where(O.side==1,O.o2,O.o1); O['po']=(1/O.ko)/(1/O.ko+1/oth)
O['pm_c']=m.predict_proba(O[feats])[:,1]; O['e_c']=O.pm_c-1/O.k
X=O.copy(); X['lp']=np.log(X.po/(1-X.po)); O['pm_o']=m.predict_proba(X[feats])[:,1]; O['e_o']=O.pm_o-1/O.ko
O['move']=O.p-O.po
def r(x,price):
    pnl=np.where(x.won==1,x[price]-1,-1.0); n=len(x)
    return f"n={n:5} win={100*x.won.mean():5.1f} roi={100*pnl.mean():+5.1f} t={pnl.mean()/(pnl.std()/np.sqrt(n)):+5.2f} u={pnl.sum():+6.1f}"
print('2026, true Pinnacle (OddsPapi) open & close,',len(O)//2,'matches')
for th in (.02,.03,.04,.06):
    a=O[O.e_o>=th]; c=O[O.e_c>=th]
    print(f"edge>={th}: pick at OPEN, bet open: {r(a,'ko')} | same picks at close: {r(a,'k')} | line moved our way {100*a.move.mean():+.2f} pts ({100*(a.move>0.005).mean():.0f}% up / {100*(a.move<-0.005).mean():.0f}% down)")
    print(f"           pick at CLOSE, bet close: {r(c,'k')}")
a=O[O.e_o>=.03]
print(a.groupby('L').apply(lambda g: pd.Series({'open':r(g,'ko'),'move':round(100*g.move.mean(),2)})).to_string())
a=a.assign(h=np.where(a.day<'2026-07-01','H1','H2')); print(a.groupby('h').apply(lambda g: r(g,'ko')).to_string())
O.to_pickle('open26.pkl')
