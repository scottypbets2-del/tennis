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
res=[]
for y in range(2021,2027):
    tr=L[L.year<y]; te=L[L.year==y]
    m=HistGradientBoostingClassifier(max_iter=300,learning_rate=0.04,max_leaf_nodes=31,min_samples_leaf=400,l2_regularization=1.0,random_state=0).fit(tr[feats],tr.won)
    te=te.assign(pm=m.predict_proba(te[feats])[:,1]); te['e']=te.pm-1/te.k
    res.append(te)
    for th in (.02,.03,.04):
        r=roi(te[te.e>=th]); print(y,th,r)
A=pd.concat(res); A.to_pickle('wf.pkl')
for th in (.02,.03,.04):
    x=A[A.e>=th]; print('ALL',th,roi(x)); print(x.groupby('L').apply(lambda g: pd.Series(roi(g))).to_string())
