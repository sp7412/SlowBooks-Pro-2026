"""Reproduce the three-profile, marker-free synthetic discovery test matrix.

Run on a known synthetic qbsynth SQLite source only. The generator profile
and local correction table are test oracles, not input to structural
discovery. No output company files are kept.
"""
import argparse, json, tempfile, time
from pathlib import Path
from qbsynth.qbw.discovery_writer import DiscoveryProfile,write_discovery_qbw,calibration,FixtureParams
import fill11,rowpage11,export11,discovery11,check11
from verify_discovery import verify,digest


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_sqlite",help="known synthetic qbsynth source")
    source=Path(parser.parse_args().source_sqlite)
    profiles=[
     DiscoveryProfile(123,64,28,-1,False,1,25,True),
     DiscoveryProfile(456,96,44,0,True,0,61,True),
     DiscoveryProfile(789,128,36,-1,True,1,86,False),
    ]
    before=digest(source)
    with tempfile.TemporaryDirectory(prefix='qbw-discovery-matrix-') as tmp:
     for profile in profiles:
      t=time.monotonic(); dest=Path(tmp)/f'{profile.seed}.qbw'; out=Path(tmp)/f'{profile.seed}.sqlite'
      summary=write_discovery_qbw(str(source),str(dest),profile=profile)
      raw=dest.read_bytes();h=discovery11.discover_header(raw)
      require(h['family']=='sa11-candidate', "discovery matrix verification failed")
      require(b'qbsynth' not in raw[:4096] and b'SYNTHETIC' not in raw[:4096].upper(), "discovery matrix verification failed")
      require(raw[0x400:0x800]==bytes(1024), "discovery matrix verification failed")
      k,ev=fill11.discover_key(raw);p=FixtureParams(profile)
      require(k==p.K, "discovery matrix verification failed")
      steps=fill11.find_steps(raw,k);repairs=fill11.repair_steps(raw,k,steps)
      require(all(step==p.step(slot) for slot,step in steps.items()), "discovery matrix verification failed")
      data=fill11.decode(raw,k,steps)
      rot=rowpage11.discover_rotation(data)
      require(rot['phase_xor']==profile.phase_xor, "discovery matrix verification failed")
      require(profile.flip_below in rot['possible_flip_cutoffs'], "discovery matrix verification failed")
      c7=calibration(profile)
      export11.export(data,c7,str(out))
      result=verify(str(source),str(out),fixture_path=dest,manifest=summary)
      require(result["allocation_report"]["native_candidate"]==1 and result["allocation_report"]["synthetic_fixture"]==0, "discovery matrix verification failed")
      accounting=check11.main(str(out))
      require(accounting in (0,None), "discovery matrix verification failed")
      require(result['records']==summary['rows'] and result['allocation_report']['free_pages']==summary['free_pages'], "discovery matrix verification failed")
      require(digest(source)==before, "discovery matrix verification failed")
      print('MATRIX_RESULT '+json.dumps({'profile':summary['profile'],'pages':summary['pages'],'free_pages':summary['free_pages'],'regional_maps':summary['regional_maps'],'result':result,'fill_anchor_pages':ev['anchor_pages'],'step_slots':len(steps),'repairs':len(repairs),'rotation_phase':rot['phase_xor'],'cutoff_candidates':rot['possible_flip_cutoffs'],'seconds':round(time.monotonic()-t,2),'accounting_pass':True}),flush=True)

if __name__=="__main__":
    main()
