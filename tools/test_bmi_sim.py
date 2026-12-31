"""Integrity checks on stationary bench summaries and wire captures."""
import csv
import json
from pathlib import Path
import struct
import tempfile
import unittest

from bmi_sim import IDS, PERIOD, prime, slot_maps
from bmi_sim_report import mask_for, summary, reconstruct


def encode(mask):
    return ''.join(f'{(mask >> (32*i)) & 0xffffffff:08x}' for i in range(8))


class StationaryWheel(unittest.TestCase):
    def test_word_order(self):
        for i in (0,1,7,31,32,33,127,239):
            self.assertEqual(mask_for(encode(1<<i)),1<<i)
        self.assertRaises(ValueError,mask_for,'0000')

    def test_rolling_masks(self):
        def sample(end):
            sent=ack=0
            for i in range(max(0,end-256),end):
                if i!=255:
                    sent|=1<<(i%256)
                    if i!=512:
                        ack|=1<<(i%256)
            ok=end-int(end>255)
            return dict(rev=1,air=dict(rev=1,rounds=end,sent=ok,failed=end-ok,
                            heard_all=ok-int(end>512)),heard_bits=encode(ack),sent_bits=encode(sent))
        snapshots=[sample(n) for n in range(0,740,13)]
        ack,sent=reconstruct(sample(740),snapshots)
        self.assertEqual(sent,((1<<740)-1)^(1<<255))
        self.assertEqual(ack,sent^(1<<512))
        self.assertRaises(ValueError,reconstruct,sample(740),snapshots[:5])
        changed=sample(260)
        changed['sent_bits']=encode(mask_for(changed['sent_bits'])^(1<<16))
        self.assertRaises(ValueError,reconstruct,sample(260),snapshots[:20]+[changed])
        snapshots[42]['heard_bits']='0'*64
        self.assertRaises(ValueError,reconstruct,sample(740),snapshots)

    def test_finds(self):
        self.assertEqual([i for i in range(20) if prime(i)],[2,3,5,7,11,13,17,19])
        self.assertFalse(prime(32767))
        self.assertTrue(prime(32749))

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)
        self.agents={}
        log=[]
        for slot,i in enumerate(IDS):
            # Same count for each, six different missing turns.
            m=63^(1<<slot)
            self.agents[i]=dict(rev=1,fault=0,armed=7,ok=[7]*4,raw=8,abs=14,
                        sent_bits=encode(63),heard_bits=encode(m),
                        air=dict(rev=1,rounds=6,sent=6,heard_all=5),
                        sim=dict(first=2,frames=[455]*4,mHz=[1600000]*4,
                                 io=0,late=0,full=0,off=0,peak=440,calc_us=1000))
            log.append(json.dumps(dict(id=i,rbt=[3,0,1],temp=40,heap=64000)))
        (self.path/'health.jsonl').write_text('\n'.join(log))
        rows={k:dict(verified=True,parts_by_cell=[2]*6,numbers=12,nonprime=0,complete_ms=600)
              for k in range(1,7)}
        meta=dict(summary=dict(expected=6,revision=1),turns=rows)
        (self.path/'air.json').write_text(json.dumps(meta))
        with (self.path/'local_tables.bin').open('wb') as f,(self.path/'arrival.csv').open('w',newline='') as g:
            w=csv.writer(g)
            w.writerow(['turn','kind','src','part','stamp','ms_from_first_gate'])
            for k in rows:
                for slot in range(6):
                    f.write(struct.pack('<5H',k,slot,2,5,5))
                    w.writerow([k,4,slot,0,0,(23/24+.05)*PERIOD*1000+(815 if k==6 else 600)])
    def report(self):
        (self.path/'agents.json').write_text(json.dumps(self.agents))
        return summary(self.path)

    def test_intersection_deadline_and_repeats(self):
        result=self.report()
        self.assertEqual(result['joint'],0)
        self.assertEqual(result['heard_range'],[5,5])
        self.assertEqual(result['emitted_all'],5)
        self.assertEqual(result['late_after_gate'],1)
        self.assertEqual(result['unique_mean'],1)
        self.assertEqual(result['received'],72)
        for b in self.agents.values():
            b['heard_bits']=encode(31)
        self.assertEqual(self.report()['joint'],5)

    def test_bad_counter(self):
        self.agents[25]['air']['heard_all']=6
        self.assertRaises(ValueError,self.report)

    def test_recovery_accounting(self):
        self.assertIsNone(self.report()['local_repairs'])
        p=self.path/'air.json'
        data=json.loads(p.read_text())
        data['summary']['schedule']=30
        p.write_text(json.dumps(data))
        for b in self.agents.values():
            b['local_fix']=[0,0,0]
            b['heard_bits']=encode(31)
        self.agents[25]['local_fix']=[2,0,2]
        self.agents[22]['local_fix']=[0,2,0]
        with (self.path/'arrival.csv').open('a',newline='') as f:
            writer=csv.writer(f)
            for k in (3,6):
                writer.writerow([k,2,1,0,27,850])
                writer.writerow([k,6,0,0,112,945])
                writer.writerow([k,2,1,0,130,968])
        r=self.report()
        self.assertEqual(r['local_repairs'],[2,2])
        self.assertEqual(r['seen_request_turns'],[3,6])
        self.assertEqual(r['seen_reply_turns'],[3,6])
        self.assertEqual(r['joint_retry_turns'],[3])

    def test_stale_revision(self):
        self.agents[28]['rev']=2
        self.assertRaises(ValueError,self.report)

    def test_channel_order(self):
        path=self.path/'air.json'
        data=json.loads(path.read_text())
        for direction in ('from_supply','to_supply'):
            slots=slot_maps(direction)
            data['summary'].update(firmware='bmi-sim11',direction=direction,slots=slots)
            path.write_text(json.dumps(data))
            for a,code in slots:
                self.agents[a]['map']=int(code)
            self.assertEqual(self.report()['received'],72)
            self.agents[25]['map']=0
            self.assertRaises(ValueError,self.report)
            self.agents[25]['map']=int(dict(slots)[25])
            for code in ('3142','3112','3145','314','31422'):
                data['summary']['slots']=[(a,code if a==22 else s) for a,s in slots]
                path.write_text(json.dumps(data))
                self.agents[22]['map']=int(code)
                if code=='3142':self.assertEqual(self.report()['received'],72)
                else:self.assertRaises(ValueError,self.report)

    def test_bad_prime(self):
        f=self.path/'local_tables.bin'
        f.write_bytes(f.read_bytes()[:-2]+struct.pack('<H',6))
        self.assertRaises(ValueError,self.report)


if __name__=='__main__':
    unittest.main()
