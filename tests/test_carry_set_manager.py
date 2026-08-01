from __future__ import annotations
import hashlib, itertools, json, os, shutil, subprocess, sys
from pathlib import Path
import pytest
ROOT = Path(__file__).resolve().parents[1]
MANAGER = ROOT / "bin" / "carry_set_manager.py"

def run(*a, cwd=None, check=True, env=None):
    p=subprocess.run(a,cwd=cwd,text=True,capture_output=True,env={**os.environ,**(env or {})})
    if check and p.returncode: raise AssertionError(f"{a}: {p.stdout} {p.stderr}")
    return p

def git(repo,*a,check=True): return run("git",*a,cwd=repo,check=check)
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def canonical(v): return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()

class FX:
  def __init__(self,tmp:Path,n=2,active=None):
    self.root=tmp; tmp.mkdir(parents=True,exist_ok=True); self.seed=tmp/'seed'; self.remote=tmp/'remote.git'; self.repo=tmp/'live'; self.venv=tmp/'venv'; self.txn=tmp/'txn'; self.art=tmp/'artifacts'
    git(tmp,'init','-q','--bare',str(self.remote)); git(tmp,'init','-q',str(self.seed)); git(self.seed,'config','user.name','fixture');git(self.seed,'config','user.email','f@invalid')
    (self.seed/'app').mkdir(); (self.seed/'app/base.txt').write_text('base\n'); (self.seed/'.gitignore').write_text('')
    git(self.seed,'add','-A');git(self.seed,'commit','-qm','base');git(self.seed,'branch','-M','main');self.base=git(self.seed,'rev-parse','HEAD').stdout.strip();git(self.seed,'remote','add','origin',str(self.remote));git(self.seed,'push','-q','-u','origin','main')
    git(tmp,'clone','-q','--branch','main',str(self.remote),str(self.repo));git(self.repo,'config','user.name','fixture');git(self.repo,'config','user.email','f@invalid')
    (self.venv/'bin').mkdir(parents=True);os.symlink(sys.executable,self.venv/'bin/python');(self.venv/'generation').write_text('old\n')
    self.art.mkdir(); self.names=[]
    for i in range(1,n+1): self.make_carry(i)
    self.write_set(self.names if active is None else active)
  def make_carry(self,i):
    name=f'c{i}'; path=f'app/c{i}.txt'; (self.seed/path).write_text(f'carry{i}\n');git(self.seed,'add','-A');git(self.seed,'commit','-qm',f'carry {i}'); head=git(self.seed,'rev-parse','HEAD').stdout.strip(); parent=git(self.seed,'rev-parse','HEAD^').stdout.strip();patch=self.art/f'{name}.patch';patch.write_text(git(self.seed,'diff','--binary',f'{parent}..{head}').stdout);git(self.seed,'reset','-q','--hard',self.base)
    pid=run('git','patch-id','--stable',check=True,cwd=self.root).stdout if False else subprocess.run(['git','patch-id','--stable'],input=patch.read_text(),text=True,capture_output=True,check=True).stdout.split()[0]
    probe=self.art/f'{name}_probe.py';probe.write_text("from pathlib import Path\nimport sys\np=Path(sys.argv[1])/%r\nraise SystemExit(0 if p.is_file() and p.read_text()==%r else 1)\n" % (path, f'carry{i}\n'))
    m={'schema':2,'name':name,'source_commit':head,'source_base':parent,'upstream_pr':f'https://example.invalid/pr/{i}','patch_file':patch.name,'patch_sha256':sha(patch),'patch_id':pid,'allowed_files':[path],'probe_file':probe.name,'probe_sha256':sha(probe),'incorporation_probe':['{python}','{artifact_dir}/'+probe.name,'{repo}'],'verification_commands':[['{python}','{artifact_dir}/'+probe.name,'{repo}']],'retirement_predicate':{'kind':'behavior_probe','required_result':'incorporated'}}
    mp=self.art/f'{name}.json';mp.write_text(json.dumps(m,indent=2,sort_keys=True)+'\n');self.names.append(name)
  def write_set(self,active):
    registry=[]
    for name in self.names:
      p=self.art/f'{name}.json';registry.append({'name':name,'manifest_file':p.name,'manifest_sha256':sha(p)})
    ordered=[next(x for x in registry if x['name']==n) for n in active]
    s={'schema':2,'registry':registry,'order':active,'membership_sha256':hashlib.sha256(canonical(ordered)).hexdigest(),'combined_verification_commands':[]}
    self.set=self.art/'carry-set.json';self.set.write_text(json.dumps(s,indent=2,sort_keys=True)+'\n')
  def cmd(self,command,check=True,extra=(),env=None):
    return run(sys.executable,str(MANAGER),command,'--repo',str(self.repo),'--venv',str(self.venv),'--transaction-dir',str(self.txn),'--artifact-dir',str(self.art),'--set-manifest','carry-set.json','--set-sha256',sha(self.set),'--upstream-ref','origin/main',*extra,check=check,env=env)
  def prepare(self): return self.cmd('prepare')
  def reconcile(self,**kw): return self.cmd('reconcile',**kw)
  def stock_reset(self): git(self.repo,'reset','-q','--hard','origin/main')
  def incorporate(self,indices):
    git(self.seed,'reset','-q','--hard','origin/main')
    for i in indices:
      (self.seed/f'app/c{i}.txt').write_text(f'carry{i}\n');git(self.seed,'add','-A');git(self.seed,'commit','-qm',f'upstream incorporates {i}')
    git(self.seed,'push','-q','origin','main');git(self.repo,'fetch','-q','origin','main')

def result(p): return json.loads(p.stdout.strip().splitlines()[-1])

def assert_restored(fx,prior):
  assert git(fx.repo,'rev-parse','HEAD').stdout.strip()==prior
  assert git(fx.repo,'status','--porcelain=v1','--untracked-files=all').stdout==''
  assert (fx.venv/'generation').read_text()=='old\n'

@pytest.mark.parametrize('count',[0,1,2])
def test_zero_one_two_ordered_carries(tmp_path,count):
  fx=FX(tmp_path,n=max(count,1),active=[f'c{i}' for i in range(1,count+1)]);fx.prepare();out=result(fx.reconcile());assert list(out['carries'])==fx.names; assert [out['carries'][n] for n in fx.names]==(['carried']*count+['retired']*(len(fx.names)-count));assert int(git(fx.repo,'rev-list','--count','origin/main..HEAD').stdout)==count

def test_future_third_carry_is_data_only(tmp_path):
  fx=FX(tmp_path,n=3);fx.prepare();out=result(fx.reconcile());assert list(out['carries'])==['c1','c2','c3'];assert int(git(fx.repo,'rev-list','--count','origin/main..HEAD').stdout)==3

@pytest.mark.parametrize('incorporated',[combo for size in range(4) for combo in itertools.combinations((1,2,3),size)])
def test_each_carry_incorporates_independently(tmp_path,incorporated):
  fx=FX(tmp_path,n=3);fx.prepare();fx.incorporate(incorporated);fx.stock_reset();out=result(fx.reconcile());assert out['carries']=={f'c{i}':('incorporated_upstream' if i in incorporated else 'carried') for i in range(1,4)}

@pytest.mark.parametrize('checkout_incorporated,installed_incorporated,expected',[(False,True,'carried'),(True,False,'incorporated_upstream')])
def test_absolute_probe_imports_checkout_not_installed_package(tmp_path,checkout_incorporated,installed_incorporated,expected):
  fx=FX(tmp_path,n=1)
  (fx.repo/'probe_target.py').write_text("from pathlib import Path\ndef incorporated(): return (Path(__file__).parent/'app/c1.txt').is_file()\n")
  git(fx.repo,'add','probe_target.py');git(fx.repo,'commit','-qm','checkout probe target');git(fx.repo,'push','-q','origin','HEAD:main');git(fx.seed,'fetch','-q','origin','main');git(fx.seed,'reset','-q','--hard','origin/main');fx.base=git(fx.repo,'rev-parse','HEAD').stdout.strip()
  if checkout_incorporated: fx.incorporate((1,));fx.stock_reset()
  installed=tmp_path/'installed';installed.mkdir();(installed/'probe_target.py').write_text(f'def incorporated(): return {installed_incorporated!r}\n')
  probe=fx.art/'c1_probe.py';probe.write_text('from probe_target import incorporated\nraise SystemExit(0 if incorporated() else 1)\n')
  manifest=fx.art/'c1.json';member=json.loads(manifest.read_text());member['probe_sha256']=sha(probe);manifest.write_text(json.dumps(member,indent=2,sort_keys=True)+'\n');fx.write_set(fx.names)
  fx.prepare();out=result(fx.reconcile(env={'PYTHONPATH':str(installed)}));assert out['carries']['c1']==expected

@pytest.mark.parametrize('position',[1,2,3])
def test_conflict_at_each_position_rolls_back_source_and_dependencies(tmp_path,position):
  fx=FX(tmp_path,n=3);prior=git(fx.repo,'rev-parse','HEAD').stdout.strip();fx.prepare();fx.incorporate(());(fx.seed/f'app/c{position}.txt').write_text('conflict\n');git(fx.seed,'add','-A');git(fx.seed,'commit','-qm','conflict');git(fx.seed,'push','-q','origin','main');git(fx.repo,'fetch','-q','origin','main');fx.stock_reset();(fx.venv/'generation').write_text('new\n');p=fx.reconcile(check=False);assert p.returncode;assert 'conflict' in p.stderr.lower();assert_restored(fx,prior)

@pytest.mark.parametrize('position',[1,2,3])
def test_verification_failure_at_each_position_rolls_back(tmp_path,position):
  fx=FX(tmp_path,n=3);prior=git(fx.repo,'rev-parse','HEAD').stdout.strip();m=fx.art/f'c{position}.json';v=json.loads(m.read_text());v['verification_commands']=[[sys.executable,'-c','raise SystemExit(7)']];m.write_text(json.dumps(v,indent=2,sort_keys=True)+'\n');fx.write_set(fx.names);fx.prepare();(fx.venv/'generation').write_text('new\n');p=fx.reconcile(check=False);assert p.returncode;assert 'verification_failed' in p.stderr;assert_restored(fx,prior)

@pytest.mark.parametrize('position',[1,2,3])
def test_probe_ambiguity_at_each_position_rolls_back(tmp_path,position):
  fx=FX(tmp_path,n=3);prior=git(fx.repo,'rev-parse','HEAD').stdout.strip();m=fx.art/f'c{position}.json';v=json.loads(m.read_text());v['incorporation_probe']=[sys.executable,'-c','raise SystemExit(2)'];m.write_text(json.dumps(v,indent=2,sort_keys=True)+'\n');fx.write_set(fx.names);fx.prepare();(fx.venv/'generation').write_text('new\n');p=fx.reconcile(check=False);assert p.returncode;assert 'ambiguous' in p.stderr;assert_restored(fx,prior)

@pytest.mark.parametrize('tamper,needle',[('set_checksum','set manifest checksum'),('member_checksum','member manifest checksum'),('patch_checksum','patch checksum'),('patch_id','patch stable identity'),('scope','patch scope'),('order','membership checksum')])
def test_artifact_tampering_fails_closed(tmp_path,tamper,needle):
  fx=FX(tmp_path)
  if tamper=='set_checksum': extra=('bad',)
  else:
    extra=()
    if tamper=='member_checksum': (fx.art/'c1.json').write_text((fx.art/'c1.json').read_text()+' ')
    elif tamper=='patch_checksum': (fx.art/'c1.patch').write_text((fx.art/'c1.patch').read_text()+'#x\n')
    elif tamper=='patch_id':
      p=fx.art/'c1.json';v=json.loads(p.read_text());v['patch_id']='0'*40;p.write_text(json.dumps(v,sort_keys=True));fx.write_set(fx.names)
    elif tamper=='scope':
      p=fx.art/'c1.json';v=json.loads(p.read_text());v['allowed_files']=['wrong'];p.write_text(json.dumps(v,sort_keys=True));fx.write_set(fx.names)
    elif tamper=='order':
      p=fx.set;v=json.loads(p.read_text());v['order'].reverse();p.write_text(json.dumps(v,sort_keys=True))
  args=[] if tamper!='set_checksum' else []
  p=run(sys.executable,str(MANAGER),'validate-artifacts','--repo',str(fx.repo),'--venv',str(fx.venv),'--transaction-dir',str(fx.txn),'--artifact-dir',str(fx.art),'--set-manifest','carry-set.json','--set-sha256',('0'*64 if tamper=='set_checksum' else sha(fx.set)),'--upstream-ref','origin/main',check=False)
  assert p.returncode;assert needle in p.stderr.lower()

def test_dirty_tree_and_extra_commit_are_rejected(tmp_path):
  fx=FX(tmp_path);(fx.repo/'dirty').write_text('x');p=fx.prepare() if False else fx.cmd('prepare',check=False);assert p.returncode and 'dirty' in p.stderr.lower();(fx.repo/'dirty').unlink();(fx.repo/'extra').write_text('x');git(fx.repo,'add','-A');git(fx.repo,'commit','-qm','extra');p=fx.cmd('prepare',check=False);assert p.returncode and 'unexpected live history' in p.stderr.lower()

@pytest.mark.parametrize('mode',['missing','duplicate','reversed'])
def test_missing_duplicate_reversed_identity_rejected(tmp_path,mode):
  fx=FX(tmp_path);fx.prepare();fx.reconcile();
  commits=git(fx.repo,'rev-list','--reverse','origin/main..HEAD').stdout.splitlines()
  if mode=='missing':
    git(fx.repo,'reset','-q','--hard',commits[0]);p=fx.cmd('audit',check=False)
  elif mode=='duplicate':
    git(fx.repo,'commit','--allow-empty','-qm','duplicate identity');shutil.rmtree(fx.txn);p=fx.cmd('prepare',check=False)
  else:
    git(fx.repo,'reset','-q','--hard','origin/main');git(fx.repo,'cherry-pick',commits[1]);git(fx.repo,'cherry-pick',commits[0]);shutil.rmtree(fx.txn);p=fx.cmd('prepare',check=False)
  assert p.returncode;assert 'history' in p.stderr.lower() or 'order' in p.stderr.lower() or 'audit failed' in p.stderr.lower()

def test_unsafe_paths_and_symlinks_rejected(tmp_path):
  fx=FX(tmp_path);m=fx.art/'c1.json';v=json.loads(m.read_text());v['patch_file']='../c1.patch';m.write_text(json.dumps(v));fx.write_set(fx.names);p=fx.cmd('validate-artifacts',check=False);assert p.returncode and 'unsafe' in p.stderr.lower()
  fx=FX(tmp_path/'second');target=fx.art/'real';target.write_bytes((fx.art/'c1.patch').read_bytes());(fx.art/'c1.patch').unlink();os.symlink(target,fx.art/'c1.patch');p=fx.cmd('validate-artifacts',check=False);assert p.returncode and 'symlink' in p.stderr.lower()

def test_interruption_rolls_back_and_preserves_evidence(tmp_path):
  fx=FX(tmp_path);prior=git(fx.repo,'rev-parse','HEAD').stdout.strip();fx.prepare();(fx.venv/'generation').write_text('new\n');p=fx.reconcile(check=False,env={'CARRY_MANAGER_INTERRUPT_AFTER':'1'});assert p.returncode;assert 'interrupted' in p.stderr.lower();assert_restored(fx,prior);assert (fx.txn/'state.json').exists()

def test_success_retains_complete_rollback_handle_across_restart(tmp_path):
  fx=FX(tmp_path);prior=git(fx.repo,'rev-parse','HEAD').stdout.strip();fx.prepare();out=result(fx.reconcile());state=json.loads((fx.txn/'state.json').read_text())
  assert out['rollback_available'] is True
  assert out['transaction_id']==state['transaction_id']
  assert (fx.txn/'venv.snapshot'/'generation').read_text()=='old\n'
  assert git(fx.repo,'rev-parse',state['backup_ref']).stdout.strip()==prior
  (fx.venv/'generation').write_text('post-restart\n')
  rolled=result(fx.cmd('rollback'));assert rolled['rollback_completed'] is True;assert_restored(fx,prior)

def test_post_success_rollback_fails_closed_on_snapshot_identity_mismatch(tmp_path):
  fx=FX(tmp_path);fx.prepare();out=result(fx.reconcile());head=out['head'];(fx.txn/'venv.snapshot'/'generation').write_text('tampered\n');(fx.venv/'generation').write_text('current\n')
  p=fx.cmd('rollback',check=False);assert p.returncode;assert 'snapshot identity mismatch' in p.stderr.lower();assert git(fx.repo,'rev-parse','HEAD').stdout.strip()==head;assert (fx.venv/'generation').read_text()=='current\n'

def test_rollback_fails_closed_on_transaction_identity_mismatch(tmp_path):
  fx=FX(tmp_path);fx.prepare();out=result(fx.reconcile());state=json.loads((fx.txn/'state.json').read_text());state['prior_head']='0'*40;(fx.txn/'state.json').write_text(json.dumps(state));p=fx.cmd('rollback',check=False);assert p.returncode;assert 'transaction identity mismatch' in p.stderr.lower();assert git(fx.repo,'rev-parse','HEAD').stdout.strip()==out['head']

def test_finalization_requires_exact_authority_and_is_idempotent(tmp_path):
  fx=FX(tmp_path);fx.prepare();out=result(fx.reconcile());state=json.loads((fx.txn/'state.json').read_text());ref=state['backup_ref'];token='Panoramix-final-acceptance:'+out['transaction_id']
  missing=fx.cmd('finalize',check=False);assert missing.returncode;assert 'final acceptance authority' in missing.stderr.lower();assert (fx.txn/'venv.snapshot').is_dir()
  wrong=fx.cmd('finalize',check=False,extra=('--final-acceptance-authority','wrong'));assert wrong.returncode;assert 'final acceptance authority mismatch' in wrong.stderr.lower();assert (fx.txn/'venv.snapshot').is_dir()
  first=result(fx.cmd('finalize',extra=('--final-acceptance-authority',token)));second=result(fx.cmd('finalize',extra=('--final-acceptance-authority',token)));assert first==second;assert first['status']=='finalized';assert first['rollback_available'] is False;assert not (fx.txn/'venv.snapshot').exists();assert git(fx.repo,'rev-parse','--verify',ref,check=False).returncode

def test_authorized_finalization_resumes_after_snapshot_cleanup_interruption(tmp_path):
  fx=FX(tmp_path);(fx.venv/'second').write_text('evidence\n');fx.prepare();out=result(fx.reconcile());token='Panoramix-final-acceptance:'+out['transaction_id']
  interrupted=fx.cmd('finalize',check=False,extra=('--final-acceptance-authority',token),env={'CARRY_MANAGER_INTERRUPT_DURING_SNAPSHOT_CLEANUP':'1'});assert interrupted.returncode;state=json.loads((fx.txn/'state.json').read_text());tomb=fx.txn/'venv.snapshot.cleanup'
  assert state['snapshot_cleanup_authorized'] is True;assert state['snapshot_cleanup_started'] is True;assert not (fx.txn/'venv.snapshot').exists();assert tomb.is_dir();assert len(list(tomb.rglob('*')))<4
  done=result(fx.cmd('finalize',extra=('--final-acceptance-authority',token)));assert done['status']=='finalized';assert not tomb.exists()

def test_finalization_fails_closed_on_unmarked_missing_or_tombstoned_snapshot(tmp_path):
  fx=FX(tmp_path/'missing');fx.prepare();out=result(fx.reconcile());token='Panoramix-final-acceptance:'+out['transaction_id'];shutil.rmtree(fx.txn/'venv.snapshot')
  missing=fx.cmd('finalize',check=False,extra=('--final-acceptance-authority',token));assert missing.returncode;assert 'snapshot missing' in missing.stderr.lower()
  fx=FX(tmp_path/'tombstoned');fx.prepare();out=result(fx.reconcile());token='Panoramix-final-acceptance:'+out['transaction_id'];os.replace(fx.txn/'venv.snapshot',fx.txn/'venv.snapshot.cleanup')
  tombstoned=fx.cmd('finalize',check=False,extra=('--final-acceptance-authority',token));assert tombstoned.returncode;assert 'unauthorized dependency cleanup tombstone' in tombstoned.stderr.lower()

def test_finalization_verifies_tombstone_before_cleanup_start(tmp_path):
  fx=FX(tmp_path);fx.prepare();out=result(fx.reconcile());token='Panoramix-final-acceptance:'+out['transaction_id'];state=json.loads((fx.txn/'state.json').read_text());state['snapshot_cleanup_authorized']=True;(fx.txn/'state.json').write_text(json.dumps(state));os.replace(fx.txn/'venv.snapshot',fx.txn/'venv.snapshot.cleanup');(fx.txn/'venv.snapshot.cleanup'/'generation').write_text('tampered\n')
  p=fx.cmd('finalize',check=False,extra=('--final-acceptance-authority',token));assert p.returncode;assert 'snapshot identity mismatch' in p.stderr.lower()

@pytest.mark.parametrize('metadata',['mtime','xattr','owner','hardlink'])
def test_post_success_rollback_fails_closed_on_snapshot_metadata_mismatch(tmp_path,metadata):
  fx=FX(tmp_path)
  if metadata=='hardlink': os.link(fx.venv/'generation',fx.venv/'generation.link')
  fx.prepare();out=result(fx.reconcile());head=out['head'];target=fx.txn/'venv.snapshot'/'generation'
  if metadata=='mtime':
    before=target.stat();os.utime(target,ns=(before.st_atime_ns,before.st_mtime_ns+1_000_000_000))
  elif metadata=='xattr':
    try: os.setxattr(target,'user.fr12-test',b'tampered')
    except OSError as exc: pytest.skip(f'xattrs unsupported: {exc}')
  elif metadata=='owner':
    if os.geteuid()!=0: pytest.skip('ownership mutation requires root')
    os.chown(target,1,1)
  else:
    parent=target.parent;before=parent.stat();replacement=parent/'replacement';shutil.copy2(target,replacement);os.replace(replacement,target);os.utime(parent,ns=(before.st_atime_ns,before.st_mtime_ns))
  p=fx.cmd('rollback',check=False);assert p.returncode;assert 'snapshot identity mismatch' in p.stderr.lower();assert git(fx.repo,'rev-parse','HEAD').stdout.strip()==head

def test_audit_and_reconcile_are_idempotent(tmp_path):
  fx=FX(tmp_path);fx.prepare();first=result(fx.reconcile());repeat=result(fx.reconcile());assert first==repeat;head=git(fx.repo,'rev-parse','HEAD').stdout.strip();a1=result(fx.cmd('audit'));a2=result(fx.cmd('audit'));assert a1==a2;shutil.rmtree(fx.txn);fx.prepare();second=result(fx.reconcile());assert first['carries']==second['carries'];assert git(fx.repo,'rev-parse','HEAD').stdout.strip()==head

def test_migration_accepts_exact_existing_first_carry_behind_new_upstream(tmp_path):
  fx=FX(tmp_path);fx.prepare();fx.reconcile();shutil.rmtree(fx.txn);(fx.seed/'app/upstream.txt').write_text('new\n');git(fx.seed,'add','-A');git(fx.seed,'commit','-qm','upstream advance');git(fx.seed,'push','-q','origin','main');git(fx.repo,'fetch','-q','origin','main');p=fx.cmd('prepare');assert result(p)['existing_carries']==['c1','c2']

@pytest.mark.parametrize('active',[combo for size in range(4) for combo in itertools.combinations(('c1','c2','c3'),size)])
def test_independent_retirement_transitions(tmp_path,active):
  fx=FX(tmp_path,n=3,active=list(active));fx.prepare();out=result(fx.reconcile());assert out['carries']=={name:('carried' if name in active else 'retired') for name in fx.names}
