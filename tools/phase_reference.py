"""Independent 24-channel, leave-one-out phase audit on synchronised archives."""
import numpy as np

def reference(streams, offsets, layout, k):
    channels=[]
    for agent,ch,pos in layout:
        x,start=streams[k,agent]
        clocks=np.asarray(offsets[k,agent])
        assert len(set(clocks[:,1]))==1 and clocks[0,1]!=0
        us=x[:,2*ch-2]
        sync=us+np.interp(us,clocks[:,0],clocks[:,2])
        channels.append((sync,(x[:,2*ch-1]/4096.)**2))
    assert len({offsets[k,a][0][1] for a,_,_ in layout})==1
    # Only timestamp alignment uses interpolation. Fit gravity harmonic on
    # the preceding turn, with 23 peers for each independent correction.
    origin=max(t[0] for t,y in channels)
    period=previous=60e6/68
    ends=max(t[-1] for t,y in channels)
    angles=[np.full(len(t),np.nan) for t,y in channels]
    top=None
    wrap=lambda x:(x+.5)%1-.5
    while origin<=ends:
        observations=[]
        for i,(t,y) in enumerate(channels):
            sl=slice(*t.searchsorted([origin,origin+period]))
            p=(t[sl]-origin)/period
            if top is not None:
                angles[i][sl]=wrap(p-prediction[i])*360
            if len(p)<60:
                observations.append(np.nan)
                continue
            m=np.column_stack([np.ones_like(p),np.cos(2*np.pi*p),np.sin(2*np.pi*p)])
            _,u,v=np.linalg.lstsq(m,y[sl],rcond=None)[0]
            observations.append(np.arctan2(-v,-u)/(2*np.pi))
        obs=np.asarray(observations)
        origin+=period
        if top is None:
            assert np.isfinite(obs).all()
            top=prediction=obs
        elif np.isfinite(obs).sum()>=18:
            delta=wrap(obs-top)
            shifts=np.array([np.nanmedian(np.delete(delta,i)) for i in range(24)])
            # Never feed the 24 separate leave-one-out predictions back into
            # one another. Advance one shared phase and preserve relative angles.
            prediction=wrap(top+shifts)
            top=wrap(top+np.nanmedian(delta))
            measured=(period+previous)/2+np.nanmedian(delta)*period
            previous,period=period,.35*period+.65*measured
    return angles
