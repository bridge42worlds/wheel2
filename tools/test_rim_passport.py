"""Synthetic wheel with nonuniform spacing, a transverse offset and shuffled channels."""
from collections import defaultdict
from pathlib import Path
import sys
import unittest
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
import rim_passport as geo


class Passport(unittest.TestCase):
    def setUp(self):
        self.layout=[[31+j//4,[3,4,1,2][j%4],j+1] for j in range(24)]
        self.frames=defaultdict(list)
        self.rates=[50,58,64,66,68,70,72]
        for k,r in enumerate(self.rates):
            for t in np.arange(0,14,1/16):
                for a in range(31,37):
                    points=[None]*4
                    for _,c,i in self.layout[(a-31)*4:(a-30)*4]:
                        rpm=r*np.pi/30
                        angle=t*rpm-np.deg2rad((i-1)*15+(2 if i==19 else 0))
                        g=(.19 if i==19 else .18)*rpm**2/9.80665
                        xyz=np.array([g-np.cos(angle),np.sin(angle)+(.04 if i==19 else 0),0])
                        points[c-1]=[round(t*1e6),*np.rint(xyz*4096)]
                    self.frames[k,a].append((points,99,0))

    def test_geometry(self):
        p=geo.estimate(self.frames,self.layout,self.rates,2,68)
        r=p['rows'][18]
        self.assertAlmostEqual(r['radius'],190,delta=.1)
        self.assertAlmostEqual(r['gap'],13,delta=.1)
        self.assertAlmostEqual(r['angle'],272,delta=.1)
        self.assertAlmostEqual(r['correction'],2.34,delta=.1)
        self.assertTrue(r['applied'])
        cmd=geo.commands(p,self.layout,2)
        self.assertEqual(cmd[35],[round(100*r['correction']),0,0,0])
        self.assertFalse(geo.commands(p,self.layout,1))
        self.assertFalse(geo.commands(p,self.layout[::-1],2))
        r['applied']=False
        self.assertEqual(geo.commands(p,self.layout,2)[35],[0]*4)

    def test_missing(self):
        for k in range(7):del self.frames[k,33]
        with self.assertRaises(ValueError):geo.estimate(self.frames,self.layout,self.rates,2,68)

    def test_reversed_rotation_keeps_place_numbers(self):
        for series in self.frames.values():
            for points,_,_ in series:
                for p in points:p[0]=14000000-p[0]
        p=geo.estimate(self.frames,self.layout,self.rates,2,68)
        self.assertEqual(p['layout'],self.layout)
        r=p['rows'][18]
        self.assertEqual(r['place'],19)
        self.assertAlmostEqual(r['gap'],13,delta=.1)
        self.assertAlmostEqual(r['angle'],272,delta=.1)
        self.assertAlmostEqual(r['correction'],-2.34,delta=.1)
        self.assertLess(r['mad'],.1)
        shuffled=self.layout[:]
        shuffled[5],shuffled[6]=shuffled[6],shuffled[5]
        with self.assertRaises(ValueError):geo.estimate(self.frames,shuffled,self.rates,2,68)

    def test_unsynced(self):
        for k in range(7):
            self.frames[k,33]=[(x,42,0) for x,_,_ in self.frames[k,33]]
        with self.assertRaises(ValueError):geo.estimate(self.frames,self.layout,self.rates,2,68)
