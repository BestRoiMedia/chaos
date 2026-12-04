import unittest
from types import SimpleNamespace as Result
from android_transport import app_health


class AndroidTransportTests(unittest.TestCase):
    def run_case(self,responses):
        items=iter(responses);now=[0.]
        def sh(*args):return Result(returncode=(r:=next(items))[0],stdout=r[1],stderr=r[2])
        def sleep(seconds):now[0]+=seconds
        return app_health(sh,'qa.app',recovery_s=.2,clock=lambda:now[0],sleep=sleep)

    def test_live_process(self):self.assertEqual(self.run_case([(0,'123\n','')])[0],'alive')
    def test_real_missing_app_still_fails(self):
        self.assertEqual(self.run_case([(1,'',''),(0,'device\n',''),(1,'','')])[0],'missing')
    def test_offline_then_recovered_is_alive(self):
        self.assertEqual(self.run_case([(1,'','device offline'),(1,'','device offline'),(0,'123\n','')]),('alive',2))
    def test_recovery_between_probes(self):
        self.assertEqual(self.run_case([(1,'','device offline'),(0,'device\n',''),(0,'123\n','')])[0],'alive')
    def test_transport_failure_distinct_from_app_exit(self):
        self.assertEqual(self.run_case([(1,'','device not found'),(1,'','device not found')]*2)[0],'transport_error')


if __name__=='__main__':unittest.main()
