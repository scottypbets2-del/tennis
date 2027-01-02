from lib import *
import numpy as np, warnings; warnings.filterwarnings('ignore')
from sklearn.ensemble import HistGradientBoostingClassifier
L=long(df); L=L[L.mlbook=='Pinnacle'].copy()
L['ep']=1/(1+10**(((L.y_elo+L.y_elos)/2-(L.x_elo+L.x_elos)/2)/400))
L['lp']=np.log(L.p/(1-L.p))
L['isQ']=((L.entry=='Q')&(L.draw=='M')).astype(int); L['oQ']=((L.oentry=='Q')&(L.draw=='M')).astype(int); L['isWC']=(L.entry=='WC').astype(int); L['oWC']=(L.oentry=='WC').astype(int)
L['seeded']=L.seed.notna().astype(int); L['oseeded']=L.oseed.notna().astype(int)
L['lvl_c']=L.L.astype('category').cat.codes; L['surf_c']=L.surf.astype('category').cat.codes; L['drawQ']=(L.draw=='Q').astype(int)
feats=['lp','ep','lvl_c','surf_c','drawQ','rnd','isQ','oQ','isWC','oWC','seeded','oseeded']+[f'{s}_{f}' for s in 'xy' for f in ['elo','elos','n','ns','rest','m7','m14','m30','lastg','last3','prevwon','f10','streak','hold','brk','three','avg_g','age','home']]
tr=L[L.year<=2022]; va=L[L.year==2023]; te=L[L.year>=2024]
m=HistGradientBoostingClassifier(max_iter=400,learning_rate=0.04,max_leaf_nodes=31,min_samples_leaf=400,l2_regularization=1.0,random_state=0)
m.fit(tr[feats],tr.won)
from sklearn.metrics import log_loss
for nm,d in (('valid 2023',va),('test 2024-26',te)):
    pm=m.predict_proba(d[feats])[:,1]
    print(nm,'logloss market',round(log_loss(d.won,d.p),5),'model',round(log_loss(d.won,pm),5))
    d=d.assign(pm=pm, e=pm-1/d.k)      # edge over the actual price (incl. margin)
    for th in (0.0,0.01,0.02,0.03,0.05):
        x=d[d.e>=th]; r=roi(x); print(f"   model p - 1/price >= {th:.2f}: n={r.get('n')} win={r.get('win')} roi={r.get('roi')} t={r.get('t')} u={r.get('units')}")
    if nm.startswith('test'):
        x=d[d.e>=0.02]
        print(x.groupby('L').apply(lambda g: pd.Series(roi(g))).to_string())
        print(x.groupby('year').apply(lambda g: pd.Series(roi(g))).to_string())
        print('fav share',(x.p>=.5).mean().round(2),'avg price',x.k.mean().round(2))
print('--- diagnose (test, e>=.02)')
d=te.assign(pm=m.predict_proba(te[feats])[:,1]); d['e']=d.pm-1/d.k; x=d[d.e>=.02].copy()
x['dis']=pd.cut((x.ep-x.p),[-1,-.3,-.15,-.05,.05,.15,.3,1])
print(x.groupby('dis',observed=True).apply(lambda g: pd.Series(roi(g))).to_string())
print(x.groupby('src',dropna=False).apply(lambda g: pd.Series(roi(g))).to_string())
x['pb']=pd.cut(x.p,[0,.2,.35,.5,.65,.8,1]); print(x.groupby('pb',observed=True).apply(lambda g: pd.Series(roi(g))).to_string())
print(x.groupby('draw').apply(lambda g: pd.Series(roi(g))).to_string())
import pickle; pickle.dump((m,feats),open('gbm.pkl','wb')); d[['mid','side','pm','e']].to_pickle('gbm_te.pkl')
from sklearn.inspection import permutation_importance
s=te.sample(40000,random_state=0); pi=permutation_importance(m,s[feats],s.won,n_repeats=2,random_state=0,scoring='neg_log_loss')
print(sorted(zip(pi.importances_mean.round(5),feats),reverse=True)[:14])
