"""Offline only. Use seven calibration plateaus, hold both experiments out."""
from wheel1_dec27 import raw,layout,cal,runs,out
from replay_phase_dec27 import replay
import rim_passport
import tablet
import pandas as pd

import numpy as np

def validate(before,after):
    # Separate axis fit, excluding the seven training and both test plateaus.
    v=pd.read_csv(out/'vectors.csv')
    frames=rim_passport.collect(raw,runs[-2:],layout)
    results=[]
    for a,c,i in layout:
        subset=v[(v.place==i)&v.step.isin([-8,-7,-6,-3,-2,-1,0])]
        b=np.polyfit((subset.rate*np.pi/30)**2/9.80665,subset[['x','y','z']],1)[0]
        for k in (22,23):
            samples=np.array([[p[c-1][0],*p[c-1][1:]] for p,g,off in frames[k-22,a]])
            samples=samples[np.argsort(samples[:,0])]
            samples=samples[np.r_[True,np.diff(samples[:,0])>1000]]
            t,old=before[k,i]
            _,new=after[k,i]
            j=np.searchsorted(t,samples[:,0]).clip(1,len(t)-1)
            j-=abs(t[j-1]-samples[:,0])<abs(t[j]-samples[:,0])
            good=(abs(t[j]-samples[:,0])<100)&(old[j]!=36000)&(new[j]!=36000)
            y=samples[good,1:]@b
            assert len(y)>100
            def bias(values):
                p=values[j[good]]*np.pi/18000
                _,u,w=np.linalg.lstsq(np.c_[np.ones(len(p)),np.cos(p),np.sin(p)],y,rcond=None)[0]
                return np.degrees(np.arctan2(-w,-u))
            results.append([k,i,len(y),bias(old),bias(new)])
    d=pd.DataFrame(results,columns=['step','place','n','before','after'])
    d.to_csv(out/'passport-validation.csv',index=False)
    print(d[['before','after']].abs().median(),d[d.place==19])

def main():
    steps=[(cal+runs)[i] for i in (3,4,9,10,11,13,17)]
    rates=pd.read_csv(out/'vectors.csv').groupby('step').rate.median().values
    speeds=[float(rates[i]) for i in (3,4,9,10,11,13,17)]
    profile=rim_passport.build(raw,steps,layout,speeds,1,68)
    profile.update(rates=speeds,date="27.12.2026")
    table=pd.DataFrame(profile['rows'])
    print(profile['mean'],table.to_string(index=False))
    shifts=rim_passport.commands(profile,layout,1)
    before,after={},{}
    base=replay(trace=before)
    new=replay(shifts,trace=after)
    validate(before,after)
    both=base.merge(new,on=['step','place','turn'],suffixes=('_old','_new'),validate='one_to_one')
    test=both[both.step>=22]
    assert len(test)==7147 and len(test[test.place==19])==298
    for a in (test,test[test.place==19]):
        for k in ('old','new'):
            print(len(a),k,'selected',a['sector_'+k].sum(),'turns missed',(a['sector_'+k]==0).sum(),
                  'unlocked',a['unlocked_'+k].sum(),'also low',a['both_'+k].sum())
    test.to_csv(out/'passport-compare.csv',index=False)
    tablet.save(out.parent/'archive-wheel-1.json',profile)

if __name__=='__main__':main()
