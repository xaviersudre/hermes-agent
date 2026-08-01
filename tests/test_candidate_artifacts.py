from __future__ import annotations
import hashlib,json,shutil,subprocess,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];ART=ROOT/'artifacts';INTEGRATION=ROOT/'integration'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def patch_id(p):return subprocess.run(['git','patch-id','--stable'],input=Path(p).read_bytes(),capture_output=True,check=True).stdout.decode().split()[0]
def test_reviewed_carry_provenance_and_order_are_pinned():
 s=json.loads((ART/'carry-set.json').read_text());assert s['order']==['fr6-origin-notification-routing','fr7-workflow-skip-cursor-ordering','fr9-profile-runtime-isolation'];f6=json.loads((ART/'fr6-manifest.json').read_text());f7=json.loads((ART/'fr7-manifest.json').read_text());f9=json.loads((ART/'fr9-manifest.json').read_text());assert f6['source_commit']=='d8da4ea335eff3e4474f64904b6a8acdd05a31ff';assert f6['patch_sha256']=='678be1a0166dc2b8aedd8157e21c10d67aef01f4bab2c446bb71bc080e03af7a';assert f6['patch_id']=='e2832f2cc14e2efb5f95ef796b71debb87f67b6a';assert f7['source_commit']=='d4433af5d913ec8ff779af376b072852bb5abf05';assert sha(ART/f7['patch_file'])==f7['patch_sha256'];assert patch_id(ART/f7['patch_file'])==f7['patch_id'];assert f9['source_commit']=='9db4314ae0ef1e56c9f746113026c113f5b8a551';assert f9['source_base']=='4b60979dc188655eb4fb81abf292890147ec2d4c';assert len(f9['allowed_files'])==17;assert f9['allowed_files']==sorted(f9['allowed_files']);assert sha(ART/f9['patch_file'])==f9['patch_sha256'];assert patch_id(ART/f9['patch_file'])==f9['patch_id']

def test_fr9_probe_is_checkout_bound_when_installed_source_contradicts(tmp_path):
 probe=ART/'fr9/test_fr9_behavior_probe.py';checkout=tmp_path/'checkout';installed=tmp_path/'installed';(checkout/'agent').mkdir(parents=True);(installed/'agent').mkdir(parents=True)
 (checkout/'agent/plugin_profile_scope.py').write_text('def selected_profile_key(value=None): return value\n')
 (checkout/'hermes_constants.py').write_text('CHECKOUT = True\n')
 (installed/'hermes_constants.py').write_text('INSTALLED = True\n')
 (installed/'agent/plugin_profile_scope.py').write_text("""\
from contextlib import contextmanager
class ProfileKey:
 def __init__(self,value): self.value=value
 def __eq__(self,other): return isinstance(other,ProfileKey) and self.value==other.value
_current=ProfileKey('default')
class ProfileProviderRegistry:
 def __init__(self): self.values={}
 def register(self,name,value,profile_key=None): self.values[(profile_key,name)]=value
 def get(self,name,profile_key=None): return self.values.get((profile_key,name))
@contextmanager
def bind_profile_key(value):
 global _current
 prior=_current;_current=ProfileKey(value)
 try: yield _current
 finally: _current=prior
def current_profile_key(): return _current
def bound_to_profile(callback):
 frozen=_current
 def bound():
  with bind_profile_key(frozen.value): return callback()
 return bound
@contextmanager
def provider_registration_transaction(value):
 snapshots=[]
 original=ProfileProviderRegistry.register
 def recording(self,name,item,profile_key=None):
  key=(profile_key,name);snapshots.append((self,key,self.values.get(key,None),key in self.values));original(self,name,item,profile_key)
 ProfileProviderRegistry.register=recording
 try: yield ProfileKey(value)
 except BaseException:
  for registry,key,prior,existed in reversed(snapshots):
   if existed: registry.values[key]=prior
   else: registry.values.pop(key,None)
  raise
 finally: ProfileProviderRegistry.register=original
""")
 env={'PYTHONPATH':str(installed),'PYTHONNOUSERSITE':'1','PYTHONDONTWRITEBYTECODE':'1'}
 p=subprocess.run([sys.executable,str(probe),str(checkout)],env=env,capture_output=True,text=True)
 assert p.returncode==1,(p.stdout,p.stderr)
 assert str(checkout) in p.stderr
 incorporated=subprocess.run([sys.executable,str(probe),str(installed)],env=env,capture_output=True,text=True)
 assert incorporated.returncode==0,(incorporated.stdout,incorporated.stderr)
def test_worker_patch_is_exact_and_restart_is_after_reconcile():
 m=json.loads((INTEGRATION/'manifest.json').read_text());live=Path('/root/.hermes/scripts/x_update_worker.sh');assert sha(live)==m['baseline_sha256'];assert sha(INTEGRATION/'x_update_worker.sh.candidate')==m['candidate_sha256'];assert sha(INTEGRATION/'x_update_worker.patch')==m['patch_sha256']
 with tempfile.TemporaryDirectory() as td:
  p=Path(td)/'x_update_worker.sh';shutil.copy2(live,p);r=subprocess.run(['git','apply','--check',str(INTEGRATION/'x_update_worker.patch')],cwd=td,capture_output=True,text=True);assert r.returncode==0,r.stderr;subprocess.run(['git','apply',str(INTEGRATION/'x_update_worker.patch')],cwd=td,check=True);assert sha(p)==m['candidate_sha256']
 text=(INTEGRATION/'x_update_worker.sh.candidate').read_text();assert text.index('carry_set_manage prepare')<text.index('"$HERMES" update --yes --backup')<text.index('carry_set_manage reconcile')<text.index('"$HERMES" gateway install --force --start-now');assert m['set_manifest_sha256'] in text
 assert m['managed_runtime']=={'node_path':'/root/.hermes/node/bin/node','node_version':'22.23.1','npm_path':'/root/.hermes/node/bin/npm','npm_version':'10.9.8'}
 assert 'NODE="/root/.hermes/node/bin/node"' in text;assert 'NPM="/root/.hermes/node/bin/npm"' in text
 assert 'EXPECTED_NODE_VERSION="22.23.1"' in text;assert 'EXPECTED_NPM_VERSION="10.9.8"' in text
 assert 'validate_managed_node' in text;assert '--validate-managed-node' in text
 assert '/usr/bin/node' not in text;assert '/usr/bin/npm' not in text;assert 'rpm -q nodejs npm' not in text
 assert subprocess.run(['bash','-n',str(INTEGRATION/'x_update_worker.sh.candidate')],capture_output=True).returncode==0
def test_activation_and_rollback_are_candidate_only():
 a=json.loads((ROOT/'ACTIVATION_MANIFEST.json').read_text());m=json.loads((INTEGRATION/'manifest.json').read_text());assert a['status']=='candidate_only';assert a['live_activation_performed'] is False;assert a['restart_performed'] is False;assert a['rollback_handle'];assert a['candidate_base']=='e444d165807f489b5c1ab8e4a612c8d09c2e67a2';assert a['current_base_evidence']['local_commit_count']==3
 assert a['manager_sha256']==m['manager_sha256']==sha(ROOT/'bin/carry_set_manager.py')
 assert a['integration_manifest_sha256']==sha(INTEGRATION/'manifest.json')
 assert a['managed_runtime']=={'node_path':'/root/.hermes/node/bin/node','node_version':'22.23.1','npm_path':'/root/.hermes/node/bin/npm','npm_version':'10.9.8'}
 assert a['current_base_evidence']['base']=='e444d165807f489b5c1ab8e4a612c8d09c2e67a2';assert a['current_base_evidence']['publish_eligible'] is True
