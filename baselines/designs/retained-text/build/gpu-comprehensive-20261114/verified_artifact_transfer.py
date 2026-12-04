"""Retry only immutable artifact reads; never replay a GPU workload."""
from pathlib import Path
import hashlib
import shlex
import subprocess

def fetch(ssh, environment, remote, destination, attempts, records, runner=subprocess.run):
    destination=Path(destination)
    partial=destination.with_name(destination.name+'.transfer-part')
    expected=None
    for attempt in range(1,attempts+1):
        record={'remote':remote,'destination':str(destination),'attempt':attempt}
        records.append(record)
        try:
            command=ssh+['sha256sum '+shlex.quote(remote)]
            result=runner(command,env=environment,stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=60)
            digest=result.stdout.decode().split()[0]
            if len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest):
                raise ValueError('Malformed artifact digest')
            if expected is None:expected=digest
            if digest!=expected:
                raise RuntimeError('Completed remote artifact changed between transfer attempts')
            with partial.open('wb') as stream:
                runner(ssh+['cat '+shlex.quote(remote)],env=environment,
                       stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.PIPE,
                       check=True,timeout=180)
            actual=hashlib.sha256(partial.read_bytes()).hexdigest()
            record.update(bytes=partial.stat().st_size,expected_sha256=expected,actual_sha256=actual)
            if actual!=expected:raise ValueError('Downloaded artifact digest mismatch')
            partial.replace(destination)
            record['status']='VERIFIED_AND_PROMOTED'
            return expected
        except (subprocess.CalledProcessError,subprocess.TimeoutExpired,ValueError) as error:
            record.update(status='READ_FAILED_NOT_PROMOTED',error=str(error))
            if partial.exists():
                record['partial_bytes']=partial.stat().st_size
                record['partial_sha256']=hashlib.sha256(partial.read_bytes()).hexdigest()
            if attempt==attempts:raise
    raise AssertionError('Unreachable')
