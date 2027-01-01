"""Offline tests with a virtual clock, temporary storage and no motor or UDP I/O."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
import monitor
import tablet
import tablet_run


class Supervision(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'1798797614355908800.plan'
        self.proc=Mock(returncode=None)
        self.motor=Mock()
        self.coils=Mock()
        stack=patch.multiple(monitor,_threshold_process=self.proc,
            _threshold_log=str(self.path.with_suffix('.log')),
            _threshold_cancel=str(self.path.with_suffix('.cancel')),
            _threshold_abort=False,motors=self.motor,coils=self.coils)
        stack.start()
        self.addCleanup(stack.stop)

    def supervise(self,read,limit=301,code=0):
        t=Mock()
        now=[0]
        t.monotonic.side_effect=lambda:now[0]
        t.sleep.side_effect=lambda sec:now.__setitem__(0,now[0]+sec)
        def poll():
            if now[0]>=limit:self.proc.returncode=code
            return self.proc.returncode
        self.proc.poll.side_effect=poll
        with patch.object(monitor,'time',t),patch.object(tablet,'read_progress',side_effect=lambda path:read(now[0])):
            monitor.supervise_tablet(self.proc,str(self.path.with_suffix('')))
        return now[0]

    def test_300s_concurrent_read_failures(self):
        def read(i):
            if i in (91,205,206,207,208,209):return {},'PermissionError'
            return dict(updated=1000+i,phase='Запись'),None
        self.assertEqual(self.supervise(read),301)
        self.motor.set.assert_not_called()
        self.assertIsNone(tablet.stop_info(self.path))
        self.assertEqual(sum(r['kind']=='warning' for r in tablet.events(self.path)),2)

    def test_stale_or_missing_never_renews_heartbeat(self):
        def read(i):
            if i>110:return {},'FileNotFoundError'
            return dict(updated=1000+min(i,90),phase='Запись'),None
        self.assertEqual(self.supervise(read),120)
        self.motor.set.assert_called_once_with(dict(stop=True))
        self.coils.all_off.assert_called_once()
        event=tablet.stop_info(self.path)
        self.assertEqual((event['source'],event['age']),('supervisor',30))
        self.assertEqual(event['last_status']['updated'],1090)
        self.assertEqual(tablet.cancel_message(self.path),event['reason'])
        self.assertIn(event['reason'],monitor.threshold_status()['progress']['alerts'])

    def test_exit_without_final_status(self):
        self.supervise(lambda i:({},'missing'),limit=2,code=9)
        self.motor.set.assert_called_once()
        self.assertEqual(tablet.stop_info(self.path)['source'],'process')

    def test_read_retry(self):
        with patch.object(Path,'read_text',side_effect=[PermissionError(),'{','{"updated":123}']):
            self.assertEqual(tablet.read_progress(self.path),({'updated':123},None))

    def test_first_stop_preserved(self):
        self.proc.poll.return_value=None
        monitor.cancel_trial('station','Стоп с пульта',client='test')
        monitor.cancel_trial('supervisor','timeout')
        self.assertEqual(tablet.stop_info(self.path)['client'],'test')
        job=tablet_run.Trial.__new__(tablet_run.Trial)
        job.path=self.path
        with self.assertRaisesRegex(RuntimeError,'Стоп с пульта'):job.check_cancel()

    def test_drive_stop_and_history(self):
        self.proc.poll.return_value=None
        tablet.save(self.path,dict(wheels=[1],seconds=300))
        monitor.trial_motor_event('drive','stall',rpm=0,duty=160)
        self.path.with_suffix('.cancel').touch()
        with patch.object(Path,'glob',return_value=[self.path]):
            history=tablet.history(self.path.parent,self.path.stem)
        self.assertEqual(history['stop']['source'],'drive')
        self.assertEqual(history['events'][0]['duty'],160)
        self.assertIn('stall',history['alerts'])

    def test_late_final_pages(self):
        job=tablet_run.Trial.__new__(tablet_run.Trial)
        job.path=self.path
        job.streams={1:(0,99,None,None)}
        job.ids={1:[22,23,25,26,27,28]}
        job.alerts=[]
        folder=self.path.parent/'99'
        folder.mkdir()
        capture=folder/'capture.jsonl'
        capture.write_text('{"run":98,"id":22,"last":1}\n')
        def finish(_):
            with capture.open('a') as f:
                for a in job.ids[1]:f.write(json.dumps(dict(run=99,last=1,id=a))+'\n')
        with patch.object(tablet_run,'ROOT',self.path.parent),patch.object(tablet_run.time,'sleep',side_effect=finish) as sleep:
            job.wait_capture()
            sleep.assert_called_once()
        self.assertFalse(job.alerts)


if __name__=='__main__':unittest.main()
