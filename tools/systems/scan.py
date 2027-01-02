from lib import *
L=long(df); L=L[L.mlbook=='Pinnacle'].copy()
L['ep']=1/(1+10**(((L.y_elo+L.y_elos)/2-(L.x_elo+L.x_elos)/2)/400))
L['edge']=L.ep-L.p
L['fav']=L.p>=0.5
C={}
C['elo edge>=5']=L.edge>=.05; C['elo edge>=10']=L.edge>=.10; C['elo edge<=-10']=L.edge<=-.10
C['rest>=60']=L.x_rest>=60; C['rest>=120']=L.x_rest>=120; C['opp rest>=60']=L.y_rest>=60; C['opp rest>=120']=L.y_rest>=120
C['rest 30-59']=(L.x_rest>=30)&(L.x_rest<60)
C['m14>=7']=L.x_m14>=7; C['opp m14>=7']=L.y_m14>=7; C['m30>=12']=L.x_m30>=12; C['opp m30>=12']=L.y_m30>=12
C['prev match 30+ games, opp <20']=(L.x_lastg>=30)&(L.y_lastg<20); C['prev <20 games, opp 30+']=(L.x_lastg<20)&(L.y_lastg>=30)
C['prev 3 sets, opp not']=(L.x_last3==1)&(L.y_last3==0); C['opp prev 3 sets, me not']=(L.x_last3==0)&(L.y_last3==1)
C['streak>=5']=L.x_streak>=5; C['streak>=8']=L.x_streak>=8; C['streak<=-4']=L.x_streak<=-4; C['opp streak>=5']=L.y_streak>=5; C['opp streak<=-4']=L.y_streak<=-4
C['f10>=.8']=L.x_f10>=.8; C['f10<=.3']=L.x_f10<=.3; C['opp f10>=.8']=L.y_f10>=.8; C['opp f10<=.3']=L.y_f10<=.3
C['home, opp away']=(L.x_home==1)&(L.y_home==0); C['away, opp home']=(L.x_home==0)&(L.y_home==1)
C['qualifier in MD']=(L.entry=='Q')&(L.draw=='M'); C['opp qualifier in MD']=(L.oentry=='Q')&(L.draw=='M')
C['wild card']=L.entry=='WC'; C['opp wild card']=L.oentry=='WC'; C['lucky loser']=L.entry=='LL'; C['opp lucky loser']=L.oentry=='LL'
C['seeded v unseeded']=L.seed.notna()&L.oseed.isna(); C['unseeded v seeded']=L.seed.isna()&L.oseed.notna()
C['age<=19']=L.x_age<=19; C['age>=33']=L.x_age>=33; C['opp age<=19']=L.y_age<=19; C['opp age>=33']=L.y_age>=33
C['new player n<15']=L.x_n<15; C['opp new n<15']=L.y_n<15; C['veteran n>=300 v n<60']=(L.x_n>=300)&(L.y_n<60); C['n<60 v veteran 300+']=(L.x_n<60)&(L.y_n>=300)
C['surface specialist (+60)']=(L.x_elos-L.x_elo)>=60; C['opp surface specialist']=(L.y_elos-L.y_elo)>=60; C['bad on surface (-60)']=(L.x_elos-L.x_elo)<=-60; C['opp bad on surface']=(L.y_elos-L.y_elo)<=-60
C['few surface matches (<10) v 40+']=(L.x_ns<10)&(L.y_ns>=40); C['40+ surface v <10']=(L.x_ns>=40)&(L.y_ns<10)
C['hold edge: hold hi, opp brk lo']=(L.x_hold-L.y_brk)>=0.62; C['opp hold edge']=(L.y_hold-L.x_brk)>=0.62
C['qualifying draw']=L.draw=='Q'; C['round 1 MD']=(L.draw=='M')&(L.rnd==1)
C['prev lost (new event)']=L.x_prevwon==0; C['won title-ish streak & rest<=3']=(L.x_streak>=4)&(L.x_rest<=3)
G={'Tour (ATP+WTA)':L.L.isin(['ATP','WTA']),'ATP':L.L=='ATP','WTA':L.L=='WTA','Chall':L.L=='Chall','WTA125':L.L=='WTA125','ITF M':L.L=='ITF M','ITF W':L.L=='ITF W','ALL':L.p>0}
F={'fav':L.fav,'dog':~L.fav,'any':L.p>0,'p .35-.65':(L.p>=.35)&(L.p<=.65),'fav .7+':L.p>=.7}
out=[]
for cn,c in C.items():
    c=c.fillna(False)
    for gn,g in G.items():
        for fn,f in F.items():
            x=L[c&g&f]
            tr=roi(x[x.year<=2023]); te=roi(x[x.year>=2024])
            if tr.get('n',0)>=250 and te.get('n',0)>=150:
                out.append((cn,gn,fn,tr['n'],tr['roi'],tr['t'],te['n'],te['win'],te['exp'],te['roi'],te['t'],te['units']))
R=pd.DataFrame(out,columns=['cond','grp','side','ntr','roitr','ttr','nte','win','exp','roite','tte','u'])
R.to_pickle('scan.pkl')
print(len(R),'tests; train roi>0:',(R.roitr>0).sum(),'; of those test roi>0:',((R.roitr>0)&(R.roite>0)).sum())
pd.set_option('display.width',250); pd.set_option('display.max_rows',200)
print(R[(R.roitr>0)&(R.ttr>=1.0)].sort_values('ttr',ascending=False).to_string(index=False))
print('--- both positive'); print(R[(R.roitr>0)&(R.roite>0)].sort_values('tte',ascending=False).to_string(index=False))
