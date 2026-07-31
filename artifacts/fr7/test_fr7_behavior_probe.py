#!/usr/bin/env python3
"""Exit 0 only when FR #7's no-cursor-leap behavior is incorporated.
Exit 1 only for the known pre-fix behavior; exit 2 for ambiguous setup/runtime errors.
"""
import os, sys, tempfile, traceback
from pathlib import Path

def load_checkout_module():
    if len(sys.argv) != 2:
        return None
    repo = Path(sys.argv[1]).resolve()
    sys.path.insert(0, str(repo))
    try:
        from hermes_cli import kanban_db
    except Exception:
        traceback.print_exc()
        return None
    try:
        Path(kanban_db.__file__).resolve().relative_to(repo)
    except (AttributeError, ValueError):
        print(f"probe imported hermes_cli outside checkout: {kanban_db.__file__}", file=sys.stderr)
        return None
    return kanban_db

kb = load_checkout_module()

def actor(capabilities=("workflow.manage",)):
    return kb.KanbanActorContext(principal_id="probe:orchestrator",profile_name="probe",board_identity="board:probe",tenant="probe",capabilities=frozenset(capabilities),source_kind="orchestrator")
def main():
  if kb is None:
    return 2
  if not hasattr(kb, 'create_workflow') or not hasattr(kb, 'skip_workflow_subscription_event'):
    return 1
  with tempfile.TemporaryDirectory(prefix="fr7-probe-") as td:
    path=Path(td)/"probe.db";os.environ["HERMES_KANBAN_DB"]=str(path);kb._INITIALIZED_PATHS.discard(str(path.resolve()));conn=kb.connect(path)
    try:
      accept=kb.create_task(conn,title="accept",assignee="probe",tenant="probe")
      kb.create_workflow(conn,workflow_id="wf_probe",name="probe",tenant="probe",designated_acceptance_task_id=accept,actor=actor(),mutation_id="create",subscription={"platform":"telegram","chat_id":"origin","notifier_profile":"default","target_states":["PASS"]})
      kb.record_workflow_outcome(conn,workflow_id="wf_probe",task_id=accept,outcome="PASS",actor=actor(("workflow.outcome",)),mutation_id="pass1",expected_version=1)
      next_accept=kb.create_task(conn,title="accept2",assignee="probe",tenant="probe");rem=kb.create_task(conn,title="rem",assignee="probe",tenant="probe");qa=kb.create_task(conn,title="qa",assignee="probe",tenant="probe")
      kb.reopen_workflow(conn,workflow_id="wf_probe",designated_acceptance_task_id=next_accept,members=[{"task_id":next_accept,"stage_key":"a2","stage_role":"acceptance","required":True},{"task_id":rem,"stage_key":"r2","stage_role":"remediation","required":True},{"task_id":qa,"stage_key":"q2","stage_role":"reverification","required":True}],actor=actor(("workflow.admin",)),mutation_id="reopen",expected_version=2,reason="probe")
      oa=actor(("workflow.outcome",));kb.record_workflow_outcome(conn,workflow_id="wf_probe",task_id=rem,outcome="PASS",actor=oa,mutation_id="rp",expected_version=3);kb.record_workflow_outcome(conn,workflow_id="wf_probe",task_id=qa,outcome="PASS",actor=oa,mutation_id="qp",expected_version=4);passed=kb.record_workflow_outcome(conn,workflow_id="wf_probe",task_id=next_accept,outcome="PASS",actor=oa,mutation_id="pass2",expected_version=5)
      events=conn.execute("SELECT id FROM kanban_workflow_events WHERE workflow_id='wf_probe' AND kind='aggregate_changed' ORDER BY id").fetchall();second=events[-1]["id"]
      try:kb.skip_workflow_subscription_event(conn,workflow_id="wf_probe",event_id=second,actor=actor(("workflow.admin",)),mutation_id="skip2",expected_version=passed["workflow"]["version"],reason="probe")
      except kb.WorkflowConflictError as exc:
        return 0 if "next pending target transition" in str(exc) else 2
      return 1
    except Exception:
      traceback.print_exc();return 2
    finally:conn.close();kb._INITIALIZED_PATHS.discard(str(path.resolve()))
if __name__=="__main__":raise SystemExit(main())
