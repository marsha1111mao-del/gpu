"""Recover a complete new-record window only when kernel snapshot continuity is proven."""
import hashlib

def new_records(before,after):
    assert before and after and before.endswith('\n') and after.endswith('\n'),'Missing/incomplete kernel snapshot'
    old=before.splitlines(keepends=True);current=after.splitlines(keepends=True)
    if after.startswith(before):
        overlap=len(old);mode='APPENDED_WITHOUT_OLD_RECORD_EVICTION'
    else:
        # Longest prefix(current) that is a suffix(old); only OLD records can
        # have been evicted if the last old records are still present in order.
        sequence=current+[object()]+old;prefix=[0]*len(sequence)
        for i in range(1,len(sequence)):
            j=prefix[i-1]
            while j and sequence[i]!=sequence[j]:j=prefix[j-1]
            if sequence[i]==sequence[j]:j+=1
            prefix[i]=j
        overlap=prefix[-1]
        assert overlap>=8,'Kernel continuity anchor lost; run records may be missing'
        anchor=''.join(old[-8:])
        assert after.count(anchor)==1,'Ambiguous kernel continuity anchor'
        assert old[-overlap:]==current[:overlap]
        mode='ONLY_OLDER_PRE_RUN_RECORDS_EVICTED'
    delta=''.join(current[overlap:])
    proof={'mode':mode,'overlap_records':overlap,'new_records':len(current)-overlap,
           'before_sha256':hashlib.sha256(before.encode()).hexdigest(),
           'after_sha256':hashlib.sha256(after.encode()).hexdigest(),
           'new_records_sha256':hashlib.sha256(delta.encode()).hexdigest()}
    return delta,proof
