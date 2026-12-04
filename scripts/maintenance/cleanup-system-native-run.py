#!/usr/bin/env python3
"""Terminate only native trial VMMs whose recorded PID/start time/path still match."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import time


def identity(pid):
    path=Path('/proc')/str(pid)
    try:
        stat=(path/'stat').read_text().rsplit(')',1)[1].split()
        return {'start_ticks':stat[19], 'argv':(path/'cmdline').read_bytes().split(b'\0')}
    except FileNotFoundError:return None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path);args=parser.parse_args()
    folder=args.folder.resolve()
    if folder.parent!=Path('/root/gpu-comprehensive') or not folder.name.startswith('system-native-'):
        raise ValueError('Cleanup is confined to an explicit native trial folder')
    path=folder/'owned-processes.json';rows=json.loads(path.read_text()) if path.exists() else []
    binary=str(folder/'firecracker').encode();result=[]
    for row in rows:
        pid=int(row['pid'])
        if pid<=1:raise ValueError('Invalid owned PID')
        live=identity(pid)
        if live is None or live['start_ticks']!=str(row['start_ticks']):
            result.append({'pid':pid,'status':'ALREADY_EXITED_OR_PID_REUSED_NOT_TOUCHED'});continue
        if binary not in live['argv']:raise ValueError(f'Owned PID {pid} command identity changed')
        os.kill(pid,signal.SIGTERM)
        deadline=time.monotonic()+12
        while time.monotonic()<deadline:
            live=identity(pid)
            if live is None or live['start_ticks']!=str(row['start_ticks']):break
            time.sleep(.1)
        else:
            # Recheck both immutable start time and command before escalation.
            live=identity(pid)
            if live and live['start_ticks']==str(row['start_ticks']) and binary in live['argv']:
                os.kill(pid,signal.SIGKILL)
        result.append({'pid':pid,'status':'OWNED_TERMINATION_REQUESTED'})
    record={'status':'OWNED_PROCESSES_CLEANUP_ONLY','processes':result}
    (folder/'owned-cleanup.json').write_text(json.dumps(record,indent=2)+'\n')
    print(json.dumps(record))


if __name__=='__main__':main()
