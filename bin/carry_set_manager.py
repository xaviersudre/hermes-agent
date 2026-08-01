#!/usr/bin/env python3
"""Manifest-driven fail-closed ordered transactional Git carry-set manager."""
from __future__ import annotations
import argparse, hashlib, json, os, re, shutil, signal, stat, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

class ManagerError(RuntimeError): pass
class InterruptedTransaction(BaseException): pass

def digest(path: Path) -> str:
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
    return h.hexdigest()
def canonical(value: Any) -> bytes:
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()
def atomic_json(path: Path,value: Any) -> None:
    path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix(path.suffix+'.tmp');tmp.write_text(json.dumps(value,indent=2,sort_keys=True)+'\n');os.replace(tmp,path)
def run(argv:list[str],cwd:Path|None=None,check=True,input_bytes:bytes|None=None,env:dict[str,str]|None=None):
    command_env={**os.environ,'LC_ALL':'C','LANG':'C',**(env or {})}
    p=subprocess.run(argv,cwd=cwd,input=input_bytes,capture_output=True,text=input_bytes is None,env=command_env)
    if check and p.returncode:
        out=p.stderr if isinstance(p.stderr,str) else p.stderr.decode(errors='replace'); out=out or (p.stdout if isinstance(p.stdout,str) else p.stdout.decode(errors='replace'))
        raise ManagerError(f"command failed ({p.returncode}): {' '.join(argv)}: {out.strip().splitlines()[0] if out.strip() else ''}")
    return p
def git(repo:Path,*args:str,check=True): return run(['git',*args],repo,check)
def gout(repo:Path,*args:str)->str:return git(repo,*args).stdout.strip()
def patch_id(data:bytes)->str:
    p=run(['git','patch-id','--stable'],check=False,input_bytes=data)
    if p.returncode or not p.stdout.split(): raise ManagerError('patch stable identity is invalid')
    return p.stdout.decode().split()[0]
def patch_scope(text:str)->list[str]:
    paths=[]
    for line in text.splitlines():
        if line.startswith('diff --git '):
            m=re.fullmatch(r'diff --git a/(.+) b/(.+)',line)
            if not m or m.group(1)!=m.group(2): raise ManagerError('patch scope contains rename or malformed path')
            p=m.group(1); parts=Path(p).parts
            if not p or p.startswith('/') or '..' in parts or any(x in ('','.git') for x in parts): raise ManagerError(f'patch scope contains unsafe path: {p}')
            paths.append(p)
    if not paths or len(paths)!=len(set(paths)): raise ManagerError('patch scope is empty or duplicated')
    return sorted(paths)
def now()->str:return datetime.now(timezone.utc).isoformat()
def tree_identity(root:Path)->str:
    if not root.is_dir() or root.is_symlink():raise ManagerError('dependency snapshot missing or unsafe')
    entries=[];hardlinks={}
    for path in [root,*sorted(root.rglob('*'),key=lambda p:str(p.relative_to(root)))]:
        rel='.' if path==root else str(path.relative_to(root));info=path.lstat();mode=info.st_mode
        try:
            xattrs=[{'name':name,'sha256':hashlib.sha256(os.getxattr(path,name,follow_symlinks=False)).hexdigest()} for name in sorted(os.listxattr(path,follow_symlinks=False))]
        except OSError as e:raise ManagerError(f'dependency snapshot metadata unreadable: {rel}: {e}')
        entry={'path':rel,'mode':stat.S_IMODE(mode),'uid':info.st_uid,'gid':info.st_gid,'mtime_ns':info.st_mtime_ns,'xattrs':xattrs}
        if stat.S_ISDIR(mode):entry['kind']='directory'
        elif stat.S_ISREG(mode):
            entry.update(kind='file',sha256=digest(path),size=info.st_size)
            if info.st_nlink>1:
                key=(info.st_dev,info.st_ino);entry['hardlink_to']=hardlinks.setdefault(key,rel)
        elif stat.S_ISLNK(mode):entry.update(kind='symlink',target=os.readlink(path))
        else:raise ManagerError(f'dependency snapshot contains unsupported object: {rel}')
        entries.append(entry)
    return hashlib.sha256(canonical(entries)).hexdigest()

class Manager:
    def __init__(self,a):
        self.repo=a.repo.resolve();self.venv=a.venv.resolve();self.txn=a.transaction_dir.resolve();self.art=a.artifact_dir.resolve();self.upstream=a.upstream_ref;self.set_path=self._leaf(self.art,a.set_manifest,'set manifest');self.expected_set_sha=a.set_sha256
        self.state_path=self.txn/'state.json';self.set:dict={};self.members:dict[str,dict]={};self.active:list[str]=[];self.final_acceptance_authority=getattr(a,'final_acceptance_authority',None)
    def _leaf(self,root:Path,name:str,label:str)->Path:
        if not isinstance(name,str) or not name or Path(name).is_absolute() or '..' in Path(name).parts or '.git' in Path(name).parts:
            raise ManagerError(f'{label} has unsafe path')
        p=root/name;cur=root
        for part in Path(name).parts:
            cur=cur/part
            if cur.is_symlink(): raise ManagerError(f'{label} must not contain a symlink')
        return p
    def validate(self):
        if not self.set_path.is_file() or self.set_path.is_symlink(): raise ManagerError('set manifest missing or symlink')
        if self.expected_set_sha and digest(self.set_path)!=self.expected_set_sha: raise ManagerError('set manifest checksum mismatch')
        try:s=json.loads(self.set_path.read_text())
        except Exception as e:raise ManagerError(f'set manifest unreadable: {e}')
        if s.get('schema')!=2:raise ManagerError('unsupported set manifest schema')
        registry=s.get('registry');order=s.get('order');
        if not isinstance(registry,list) or not isinstance(order,list):raise ManagerError('set registry/order invalid')
        names=[x.get('name') for x in registry if isinstance(x,dict)]
        if len(names)!=len(registry) or any(not isinstance(n,str) or not n for n in names) or len(set(names))!=len(names):raise ManagerError('duplicate or invalid registry identity')
        if len(set(order))!=len(order) or any(n not in names for n in order):raise ManagerError('duplicate, missing, or unknown ordered identity')
        ordered=[next(x for x in registry if x['name']==n) for n in order]
        expected_membership=hashlib.sha256(canonical(ordered)).hexdigest()
        if s.get('membership_sha256')!=expected_membership:raise ManagerError('membership checksum mismatch (order or identity tampering)')
        members={}
        required={'schema','name','source_commit','source_base','upstream_pr','patch_file','patch_sha256','patch_id','allowed_files','probe_file','probe_sha256','incorporation_probe','verification_commands','retirement_predicate'}
        for entry in registry:
            if set(entry)!={'name','manifest_file','manifest_sha256'}:raise ManagerError('registry entry shape invalid')
            mp=self._leaf(self.art,entry['manifest_file'],'member manifest')
            if not mp.is_file() or digest(mp)!=entry['manifest_sha256']:raise ManagerError(f"member manifest checksum mismatch: {entry['name']}")
            try:m=json.loads(mp.read_text())
            except Exception as e:raise ManagerError(f"member manifest unreadable: {entry['name']}: {e}")
            if m.get('schema')!=2 or required-set(m):raise ManagerError(f"member manifest schema/keys invalid: {entry['name']}")
            if m['name']!=entry['name']:raise ManagerError('member manifest identity mismatch')
            if not isinstance(m['upstream_pr'],str) or not m['upstream_pr'].startswith('https://'):raise ManagerError('upstream PR URL invalid')
            allowed=m['allowed_files']
            if not isinstance(allowed,list) or not allowed or allowed!=sorted(allowed) or len(set(allowed))!=len(allowed):raise ManagerError('allowed file list must be nonempty, unique, and sorted')
            for p in allowed:
                if not isinstance(p,str) or p.startswith('/') or '..' in Path(p).parts or '.git' in Path(p).parts:raise ManagerError(f'allowed file has unsafe path: {p}')
            pp=self._leaf(self.art,m['patch_file'],'patch file');probe=self._leaf(self.art,m['probe_file'],'probe file')
            if not pp.is_file() or pp.is_symlink():raise ManagerError('patch file missing or symlink')
            if not probe.is_file() or probe.is_symlink():raise ManagerError('probe file missing or symlink')
            if digest(pp)!=m['patch_sha256']:raise ManagerError(f"patch checksum mismatch: {m['name']}")
            if digest(probe)!=m['probe_sha256']:raise ManagerError(f"probe checksum mismatch: {m['name']}")
            data=pp.read_bytes()
            if patch_scope(data.decode('utf-8'))!=allowed:raise ManagerError(f"patch scope mismatch: {m['name']}")
            if patch_id(data)!=m['patch_id']:raise ManagerError(f"patch stable identity mismatch: {m['name']}")
            if m['retirement_predicate']!={'kind':'behavior_probe','required_result':'incorporated'}:raise ManagerError('retirement predicate invalid')
            self._validate_command(m['incorporation_probe']);
            for c in m['verification_commands']:self._validate_command(c)
            m['_patch']=pp;m['_probe']=probe;members[m['name']]=m
        for c in s.get('combined_verification_commands',[]):self._validate_command(c)
        self.set=s;self.members=members;self.active=order
        return {'status':'artifacts_valid','set_sha256':digest(self.set_path),'membership_sha256':expected_membership,'order':order,'registry':names}
    def _validate_command(self,c):
        if not isinstance(c,list) or not c or not all(isinstance(x,str) and x for x in c):raise ManagerError('manifest command must be nonempty string array')
    def ensure_repo(self):
        if not (self.repo/'.git').exists():raise ManagerError('not a git checkout')
        gout(self.repo,'rev-parse','--verify','HEAD');gout(self.repo,'rev-parse','--verify',self.upstream)
    def ensure_clean(self):
        s=gout(self.repo,'status','--porcelain=v1','--untracked-files=all')
        if s:raise ManagerError(f'live tree is dirty: {s.splitlines()[0]}')
    def commit_identity(self,commit):
        data=git(self.repo,'show','--pretty=format:','--binary',commit).stdout.encode();pid=patch_id(data);paths=sorted(gout(self.repo,'diff-tree','--no-commit-id','--name-only','-r',commit).splitlines());return pid,paths
    def history(self):
        upstream=gout(self.repo,'rev-parse',self.upstream);head=gout(self.repo,'rev-parse','HEAD')
        if head==upstream:return []
        if git(self.repo,'merge-base','--is-ancestor',head,self.upstream,check=False).returncode==0:return []
        if git(self.repo,'merge-base','--is-ancestor',self.upstream,head,check=False).returncode==0:
            base=self.upstream
        else:
            base=gout(self.repo,'merge-base',self.upstream,'HEAD')
            if not base:raise ManagerError('unexpected live history divergence')
        commits=gout(self.repo,'rev-list','--reverse',f'{base}..HEAD').splitlines()
        if len(commits)>len(self.active):raise ManagerError('unexpected live history: extra or duplicate commit')
        identities=[]; last_index=-1
        for c in commits:
            pid,paths=self.commit_identity(c)
            matches=[n for n in self.active if self.members[n]['patch_id']==pid and self.members[n]['allowed_files']==paths]
            if len(matches)!=1:raise ManagerError('unexpected live history identity/scope')
            name=matches[0];index=self.active.index(name)
            if index<=last_index:raise ManagerError('unexpected live history duplicate/reversed order')
            identities.append(name);last_index=index
        return identities
    def _snapshot(self):
        backup='refs/carry-set-backups/'+hashlib.sha256(str(self.txn).encode()).hexdigest()[:20];prior=gout(self.repo,'rev-parse','HEAD');git(self.repo,'update-ref',backup,prior)
        try:
            p=run(['cp','-a','--reflink=auto',str(self.venv),str(self.txn/'venv.snapshot')],check=False)
            if p.returncode:raise ManagerError('dependency snapshot failed')
            return backup,prior,tree_identity(self.txn/'venv.snapshot')
        except BaseException:
            git(self.repo,'update-ref','-d',backup,check=False);raise
    def _transaction_id(self,s):
        keys=('schema','repo','venv','transaction_dir','artifact_dir','set_manifest','upstream_ref','prior_head','prior_tree','prior_upstream','backup_ref','set_sha256','membership_sha256','snapshot_identity')
        try:return hashlib.sha256(canonical({k:s[k] for k in keys})).hexdigest()
        except KeyError as e:raise ManagerError(f'transaction identity field missing: {e.args[0]}')
    def _bound_state(self,statuses=None):
        s=self.state()
        if s.get('schema')!=3:raise ManagerError('unsupported transaction state schema')
        bindings={'repo':str(self.repo),'venv':str(self.venv),'transaction_dir':str(self.txn),'artifact_dir':str(self.art),'set_manifest':str(self.set_path),'upstream_ref':self.upstream,'set_sha256':self.expected_set_sha}
        if any(s.get(k)!=v for k,v in bindings.items()):raise ManagerError('transaction binding/status mismatch')
        expected_ref='refs/carry-set-backups/'+hashlib.sha256(str(self.txn).encode()).hexdigest()[:20]
        if s.get('backup_ref')!=expected_ref:raise ManagerError('transaction backup ref identity mismatch')
        if s.get('transaction_id')!=self._transaction_id(s):raise ManagerError('transaction identity mismatch')
        if statuses is not None and s.get('status') not in statuses:raise ManagerError('transaction binding/status mismatch')
        return s
    def _assert_rollback_artifacts(self,s):
        ref=git(self.repo,'rev-parse','--verify',s['backup_ref'],check=False)
        if ref.returncode:raise ManagerError('backup ref missing')
        if ref.stdout.strip()!=s['prior_head']:raise ManagerError('backup ref mismatch')
        snap=self.txn/'venv.snapshot'
        if tree_identity(snap)!=s['snapshot_identity']:raise ManagerError('dependency snapshot identity mismatch')
    def prepare(self):
        val=self.validate();self.ensure_repo();self.ensure_clean();existing=self.history()
        if self.txn.exists():raise ManagerError('transaction directory already exists')
        if not self.venv.is_dir():raise ManagerError('dependency environment missing')
        self.txn.mkdir(parents=True,mode=0o700)
        try:
            backup,prior,snapshot_identity=self._snapshot();state={'schema':3,'status':'prepared','prepared_at':now(),'repo':str(self.repo),'venv':str(self.venv),'transaction_dir':str(self.txn),'artifact_dir':str(self.art),'set_manifest':str(self.set_path),'upstream_ref':self.upstream,'prior_head':prior,'prior_tree':gout(self.repo,'rev-parse','HEAD^{tree}'),'prior_upstream':gout(self.repo,'rev-parse',self.upstream),'backup_ref':backup,'set_sha256':val['set_sha256'],'membership_sha256':val['membership_sha256'],'snapshot_identity':snapshot_identity,'existing_carries':existing,'carries':{n:('retired' if n not in self.active else 'pending') for n in self.members},'rollback_completed':False}
            state['transaction_id']=self._transaction_id(state);atomic_json(self.state_path,state);return {'status':'prepared','transaction_id':state['transaction_id'],'prior_head':prior,'existing_carries':existing,'order':self.active,'rollback_available':True}
        except BaseException:
            shutil.rmtree(self.txn,ignore_errors=True);raise
    def state(self):
        try:return json.loads(self.state_path.read_text())
        except Exception as e:raise ManagerError(f'transaction state unreadable: {e}')
    def expand(self,c,m=None):
        vals={'python':str(self.venv/'bin/python'),'repo':str(self.repo),'artifact_dir':str(self.art),'transaction_dir':str(self.txn)}
        try:return [x.format(**vals) for x in c]
        except KeyError as e:raise ManagerError(f'unknown command placeholder: {e}')
    def check(self,c,label,absent_ok=False):
        argv=self.expand(c);p=run(argv,self.repo,check=False,env={'PYTHONPATH':str(self.repo),'PYTHONNOUSERSITE':'1','PYTHONDONTWRITEBYTECODE':'1'});self.txn.mkdir(parents=True,exist_ok=True)
        with (self.txn/'verification.log').open('a') as f:f.write(f"$ {' '.join(argv)}\n[exit {p.returncode}]\n{p.stdout}{p.stderr}\n")
        if absent_ok:
            if p.returncode==0:return True
            if p.returncode==1:return False
            raise ManagerError(f'{label} ambiguous (exit {p.returncode})')
        if p.returncode:raise ManagerError(f'{label} failed (exit {p.returncode})')
    def _safe_targets(self,m):
        for rel in m['allowed_files']:
            p=self.repo/rel
            cur=self.repo
            for part in Path(rel).parts:
                cur=cur/part
                if cur.is_symlink():raise ManagerError(f'unsafe path/symlink target: {rel}')
    def _commit(self,m):
        self._safe_targets(m);check=git(self.repo,'apply','--check',str(m['_patch']),check=False)
        if check.returncode:raise ManagerError(f"conflict: {m['name']}")
        git(self.repo,'apply','--index',str(m['_patch']))
        git(self.repo,'-c','user.name=Hermes Carry Set Manager','-c','user.email=carry-set@localhost.invalid','commit','-m',f"carry: {m['name']}",'-m',f"Reviewed-source-commit: {m['source_commit']}\nApproved-patch-sha256: {m['patch_sha256']}\nApproved-patch-id: {m['patch_id']}")
    def _quarantine(self,state):
        raw=git(self.repo,'status','--porcelain=v1','-z','--untracked-files=all').stdout
        for rec in raw.split('\0'):
            if not rec.startswith('?? '):continue
            rel=rec[3:];p=Path(rel)
            if p.is_absolute() or '..' in p.parts:raise ManagerError('unsafe untracked rollback path')
            src=self.repo/p;dst=self.txn/'source-evidence'/'untracked'/p;dst.parent.mkdir(parents=True,exist_ok=True);os.replace(src,dst);state.setdefault('source_evidence',[]).append({'path':rel,'quarantined_path':str(dst.relative_to(self.txn))});atomic_json(self.state_path,state)
    def rollback(self,failure=None):
        s=self._bound_state({'prepared','succeeded','failed','rolled_back'});prior=s['prior_head']
        if s.get('rollback_completed'):
            if gout(self.repo,'rev-parse','HEAD')!=prior:raise ManagerError('completed rollback source mismatch')
            self.ensure_clean();return {'status':s['status'],'rollback_completed':True,'head':prior}
        self._assert_rollback_artifacts(s)
        self._quarantine(s);git(self.repo,'reset','--hard',prior)
        snap=self.txn/'venv.snapshot'
        failed=self.txn/'failed-venv';os.replace(self.venv,failed)
        try:os.replace(snap,self.venv)
        except BaseException:os.replace(failed,self.venv);raise
        s.update(status='failed' if failure else 'rolled_back',failure=failure,rollback_completed=True,rollback_available=False,rolled_back_at=now(),final_head=gout(self.repo,'rev-parse','HEAD'));atomic_json(self.state_path,s)
        return {'status':s['status'],'rollback_completed':True,'head':s['final_head']}
    def _success_result(self,s):
        return {'status':'succeeded','transaction_id':s['transaction_id'],'carries':s['carries'],'head':s['final_head'],'upstream':s['final_upstream'],'changed_files':s['changed_files'],'rollback_available':True,'publish_eligible':True}
    def _finish(self,statuses):
        upstream=gout(self.repo,'rev-parse',self.upstream);head=gout(self.repo,'rev-parse','HEAD')
        if git(self.repo,'merge-base','--is-ancestor',upstream,head,check=False).returncode!=0:
            raise ManagerError('final history is not based directly on selected upstream')
        existing=self.history();expected=[n for n in self.active if statuses[n]=='carried']
        if existing!=expected:raise ManagerError(f'final history accounting mismatch: expected {expected}, found {existing}')
        self.ensure_clean();s=self._bound_state({'prepared'});self._assert_rollback_artifacts(s);s.update(status='succeeded',finished_at=now(),carries=statuses,final_head=gout(self.repo,'rev-parse','HEAD'),final_upstream=gout(self.repo,'rev-parse',self.upstream),changed_files=sorted(gout(self.repo,'diff','--name-only',f'{self.upstream}..HEAD').splitlines()),rollback_available=True);atomic_json(self.state_path,s)
        return self._success_result(s)
    def reconcile(self):
        self.validate();s=self.state()
        if s.get('status')=='succeeded':s=self._bound_state({'succeeded'});self._assert_rollback_artifacts(s);return self._success_result(s)
        s=self._bound_state({'prepared'})
        statuses={n:('retired' if n not in self.active else 'pending') for n in self.members};current=None
        old_handlers={}
        def interrupted(sig,frame):raise InterruptedTransaction(f'interrupted by signal {sig}')
        for sig in (signal.SIGINT,signal.SIGTERM):old_handlers[sig]=signal.signal(sig,interrupted)
        try:
            self.ensure_repo();self.ensure_clean();existing=self.history()
            for name in existing:statuses[name]='carried'
            for index,name in enumerate(self.active,1):
                current=name;m=self.members[name]
                if statuses[name]=='carried':
                    for i,c in enumerate(m['verification_commands'],1):self.check(c,f'{name} verification {i}')
                    continue
                incorporated=self.check(m['incorporation_probe'],f'{name} incorporation probe',absent_ok=True)
                if incorporated:statuses[name]='incorporated_upstream'
                else:
                    self._commit(m);statuses[name]='carried'
                    for i,c in enumerate(m['verification_commands'],1):
                        try:self.check(c,f'{name} verification {i}')
                        except ManagerError as e:raise ManagerError(f'verification_failed: {name}: {e}')
                if os.environ.get('CARRY_MANAGER_INTERRUPT_AFTER')==str(index):raise InterruptedTransaction(f'interrupted after {name}')
            for i,c in enumerate(self.set.get('combined_verification_commands',[]),1):self.check(c,f'combined verification {i}')
            return self._finish(statuses)
        except BaseException as e:
            if isinstance(e,(KeyboardInterrupt,InterruptedTransaction)):message=f'interrupted: {e}'
            else:message=str(e)
            if current:
                statuses[current]='verification_failed' if 'verification_failed' in message else ('conflict' if 'conflict' in message else statuses[current])
            s=self.state();s['carries']=statuses;atomic_json(self.state_path,s)
            try:self.rollback(failure=message)
            except BaseException as rb:raise ManagerError(f'{message}; rollback also failed: {rb}')
            raise ManagerError(f'{message}; prior source and dependency snapshot restored')
        finally:
            for sig,h in old_handlers.items():signal.signal(sig,h)
    def finalize(self):
        s=self._bound_state({'succeeded','finalized'});expected='Panoramix-final-acceptance:'+s['transaction_id']
        if not self.final_acceptance_authority:raise ManagerError('explicit final acceptance authority is required')
        if self.final_acceptance_authority!=expected:raise ManagerError('final acceptance authority mismatch')
        snap=self.txn/'venv.snapshot';tomb=self.txn/'venv.snapshot.cleanup';ref=s['backup_ref']
        if s['status']=='finalized':
            if snap.exists() or tomb.exists() or git(self.repo,'rev-parse','--verify',ref,check=False).returncode==0:raise ManagerError('finalized rollback cleanup mismatch')
            return {'status':'finalized','transaction_id':s['transaction_id'],'rollback_available':False}
        if gout(self.repo,'rev-parse','HEAD')!=s['final_head']:raise ManagerError('final source identity mismatch')
        self.ensure_clean()
        if not s.get('snapshot_cleanup_authorized'):
            if tomb.exists():raise ManagerError('unauthorized dependency cleanup tombstone')
            self._assert_rollback_artifacts(s);s['snapshot_cleanup_authorized']=True;s['cleanup_authorized_at']=now();atomic_json(self.state_path,s)
        if snap.exists():
            if tomb.exists():raise ManagerError('dependency cleanup state mismatch')
            if tree_identity(snap)!=s['snapshot_identity']:raise ManagerError('dependency snapshot identity mismatch')
            os.replace(snap,tomb)
        elif not tomb.exists() and not s.get('snapshot_cleanup_started'):raise ManagerError('dependency snapshot missing or unsafe')
        if not s.get('snapshot_cleanup_started'):
            if tree_identity(tomb)!=s['snapshot_identity']:raise ManagerError('dependency snapshot identity mismatch')
            s['snapshot_cleanup_started']=True;atomic_json(self.state_path,s)
        if tomb.exists():
            if os.environ.get('CARRY_MANAGER_INTERRUPT_DURING_SNAPSHOT_CLEANUP')=='1':
                child=next((p for p in sorted(tomb.rglob('*'),key=lambda p:str(p.relative_to(tomb))) if not p.is_dir() or p.is_symlink()),None)
                if child is not None:child.unlink()
                raise ManagerError('interrupted during authorized dependency snapshot cleanup')
            shutil.rmtree(tomb)
        s['snapshot_cleanup_completed']=True;atomic_json(self.state_path,s)
        ref_result=git(self.repo,'rev-parse','--verify',ref,check=False)
        if ref_result.returncode==0:
            if ref_result.stdout.strip()!=s['prior_head']:raise ManagerError('backup ref mismatch')
            if not s.get('backup_ref_cleanup_authorized'):
                s['backup_ref_cleanup_authorized']=True;atomic_json(self.state_path,s)
            git(self.repo,'update-ref','-d',ref)
        elif not s.get('backup_ref_cleanup_authorized'):raise ManagerError('backup ref missing')
        s.update(status='finalized',rollback_available=False,backup_ref_cleanup_completed=True,finalized_at=now());atomic_json(self.state_path,s)
        return {'status':'finalized','transaction_id':s['transaction_id'],'rollback_available':False}
    def audit(self):
        self.validate();self.ensure_repo();self.ensure_clean();existing=self.history();statuses={n:('retired' if n not in self.active else 'pending') for n in self.members}
        for n in existing:statuses[n]='carried'
        for n in self.active:
            if statuses[n]=='carried':continue
            statuses[n]='incorporated_upstream' if self.check(self.members[n]['incorporation_probe'],f'{n} incorporation probe',absent_ok=True) else 'conflict'
        if any(v in ('pending','conflict','verification_failed') for v in statuses.values()):raise ManagerError(f'audit failed: {statuses}')
        return {'status':'clean','carries':statuses,'head':gout(self.repo,'rev-parse','HEAD'),'upstream':gout(self.repo,'rev-parse',self.upstream),'publish_eligible':True}

def parser():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',choices=['validate-artifacts','prepare','reconcile','rollback','audit','finalize']);p.add_argument('--repo',type=Path,required=True);p.add_argument('--venv',type=Path,required=True);p.add_argument('--transaction-dir',type=Path,required=True);p.add_argument('--artifact-dir',type=Path,required=True);p.add_argument('--set-manifest',default='carry-set.json');p.add_argument('--set-sha256',required=True);p.add_argument('--upstream-ref',default='origin/main');p.add_argument('--final-acceptance-authority');return p

def main():
    a=parser().parse_args();m=Manager(a)
    try:
        out={'validate-artifacts':m.validate,'prepare':m.prepare,'reconcile':m.reconcile,'rollback':m.rollback,'audit':m.audit,'finalize':m.finalize}[a.command]();print(json.dumps(out,sort_keys=True));return 0
    except ManagerError as e:print(f'carry-set manager failed: {e}',file=sys.stderr);return 1
if __name__=='__main__':raise SystemExit(main())
