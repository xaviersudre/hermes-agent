from __future__ import annotations
import hashlib,json,shutil,subprocess,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];ART=ROOT/'artifacts';INTEGRATION=ROOT/'integration'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def patch_id(p):return subprocess.run(['git','patch-id','--stable'],input=Path(p).read_bytes(),capture_output=True,check=True).stdout.decode().split()[0]
def test_reviewed_carry_provenance_and_order_are_pinned():
 s=json.loads((ART/'carry-set.json').read_text());assert s['order']==['fr6-origin-notification-routing','fr7-workflow-skip-cursor-ordering'];f6=json.loads((ART/'fr6-manifest.json').read_text());f7=json.loads((ART/'fr7-manifest.json').read_text());assert f6['source_commit']=='d8da4ea335eff3e4474f64904b6a8acdd05a31ff';assert f6['patch_sha256']=='678be1a0166dc2b8aedd8157e21c10d67aef01f4bab2c446bb71bc080e03af7a';assert f6['patch_id']=='e2832f2cc14e2efb5f95ef796b71debb87f67b6a';assert f7['source_commit']=='d4433af5d913ec8ff779af376b072852bb5abf05';assert sha(ART/f7['patch_file'])==f7['patch_sha256'];assert patch_id(ART/f7['patch_file'])==f7['patch_id']
def test_worker_patch_is_exact_and_restart_is_after_reconcile():
 m=json.loads((INTEGRATION/'manifest.json').read_text());live=Path('/root/.hermes/scripts/x_update_worker.sh');assert sha(live)==m['baseline_sha256'];assert sha(INTEGRATION/'x_update_worker.sh.candidate')==m['candidate_sha256'];assert sha(INTEGRATION/'x_update_worker.patch')==m['patch_sha256']
 with tempfile.TemporaryDirectory() as td:
  p=Path(td)/'x_update_worker.sh';shutil.copy2(live,p);r=subprocess.run(['git','apply','--check',str(INTEGRATION/'x_update_worker.patch')],cwd=td,capture_output=True,text=True);assert r.returncode==0,r.stderr;subprocess.run(['git','apply',str(INTEGRATION/'x_update_worker.patch')],cwd=td,check=True);assert sha(p)==m['candidate_sha256']
 text=(INTEGRATION/'x_update_worker.sh.candidate').read_text();assert text.index('carry_set_manage prepare')<text.index('"$HERMES" update --yes --backup')<text.index('carry_set_manage reconcile')<text.index('"$HERMES" gateway install --force --start-now');assert m['set_manifest_sha256'] in text
 assert subprocess.run(['bash','-n',str(INTEGRATION/'x_update_worker.sh.candidate')],capture_output=True).returncode==0
def test_activation_and_rollback_are_candidate_only():
 a=json.loads((ROOT/'ACTIVATION_MANIFEST.json').read_text());assert a['status']=='candidate_only';assert a['live_activation_performed'] is False;assert a['restart_performed'] is False;assert a['rollback_handle'];assert a['candidate_base']=='126ff7071b6b755055879648f4e859b3187d0fac'
