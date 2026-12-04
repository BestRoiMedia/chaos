"""An unavailable ADB transport is not evidence that the app process died."""
import time


def app_health(sh, package, recovery_s=5, clock=time.monotonic, sleep=time.sleep):
    deadline=clock()+recovery_s
    attempts=0
    while True:
        attempts+=1
        result=sh('shell','pidof',package)
        if result.returncode==0 and result.stdout.strip():return 'alive',attempts
        state=sh('get-state')
        if state.returncode==0 and state.stdout.strip()=='device':
            # Confirm after transport recovery before classifying a real exit.
            confirm=sh('shell','pidof',package)
            if confirm.returncode==0 and confirm.stdout.strip():return 'alive',attempts
            if confirm.returncode in (0,1) and not confirm.stderr.strip():return 'missing',attempts
        if clock()>=deadline:return 'transport_error',attempts
        sleep(.2)
