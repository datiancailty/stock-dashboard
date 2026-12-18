from _test_paths import SCRIPTS
import importlib.util,json,sys,unittest
from pathlib import Path
from unittest.mock import patch
class RefreshTests(unittest.TestCase):
 def module(self):
  p=SCRIPTS/'dashboard_refresh_sync.py'
  self.assertTrue(p.exists(),'combined independent refresh entrypoint missing')
  spec=importlib.util.spec_from_file_location('refresh_test',p); m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
 def test_actions_session_is_masked_before_health_and_all_six_children(self):
  import io, subprocess, copy
  from contextlib import nullcontext
  import dashboard_private_session as auth
  from dashboard_refresh_health import HealthReporter
  import part4_official_announcement_sync as adapter
  m=self.module()
  for supplied in (False,True):
   token='synthetic_token'; env={'DASHBOARD_USERNAME':'unit','DASHBOARD_PASSWORD':'synthetic_password','GITHUB_ACTIONS':'true','SUPABASE_ANON_KEY':'synthetic-public'}
   if supplied:env['DASHBOARD_ACCESS_TOKEN']=token
   events=[]; health={}
   class Output(io.StringIO):
    def flush(self):events.append(('flush',self.getvalue()))
   def login(*args):
    events.append('login');return {'access_token':token,'refresh_token':'unused'}
   def rpc(w,c,t,name,body):
    self.assertEqual(t,token);events.append('health')
    if name=='personal_sync_refresh_health':health.update(copy.deepcopy(body['p_health']))
    return health
   def child(cmd,child_env):
    self.assertEqual(child_env['DASHBOARD_ACCESS_TOKEN'],token);self.assertNotIn('DASHBOARD_PASSWORD',child_env)
    self.assertNotIn(token,str(cmd));events.append('child')
    return subprocess.CompletedProcess(cmd,0,json.dumps({'status':'ok','published':True,'category':'synthetic_password'}),'')
   with patch.dict(m.os.environ,env,clear=True),patch.object(auth,'login_request',side_effect=login) as authenticate,patch.object(auth,'session_lock',return_value=nullcontext()),patch.object(adapter,'private_rpc',side_effect=rpc),patch.object(adapter,'part4_writer_secret',return_value='unit'),patch.object(m,'_run_child',side_effect=child),patch('sys.stdout',Output()):
    result=m.run_refresh(True,HealthReporter(adapter=adapter));self.assertEqual(dict(m.os.environ),env)
   self.assertEqual(result['status'],'ok');self.assertNotIn('synthetic_password',json.dumps(result))
   self.assertEqual(authenticate.call_count,0 if supplied else 1);self.assertEqual(events.count('child'),6)
   prefix=[] if supplied else ['login']
   self.assertEqual(events[:len(prefix)+2],prefix+[('flush','::add-mask::synthetic_token\n'),'health'])
 def test_stage_diagnostics_are_timed_sanitized_and_stderr_only(self):
  import io,subprocess
  m=self.module();err=io.StringIO();out=io.StringIO()
  def child(cmd,env):
   name=env['DASHBOARD_DIAGNOSTICS_STAGE']
   if name=='forward':raise subprocess.TimeoutExpired('private command',1,stderr=b'private detail')
   category='private_payload' if name=='news' else 'complete'
   return subprocess.CompletedProcess(cmd,0,json.dumps({'status':'ok','category':category,'published':True}),'private stderr')
  with patch.dict(m.os.environ,{},clear=True),patch.object(m,'_run_child',side_effect=child),patch('time.monotonic',side_effect=range(12)),patch('sys.stderr',err),patch('sys.stdout',out):
   result=m.run_refresh(True)
  self.assertEqual(result['stages']['forward'],{'status':'error','category':'stage_timeout','published':None})
  self.assertEqual(out.getvalue(),'')
  expected=[]
  for name in ('notices','quotes','technical','news','forward','recommendations'):
   status,category={'news':('ok','unknown_error'),'forward':('error','stage_timeout')}.get(name,('ok','complete'))
   expected.append(f'[stage] {name} status={status} category={category} elapsed=1.0s')
  self.assertEqual(err.getvalue().splitlines(),expected)
 def test_incremental_count_is_a_bounded_forward_aggregate_only(self):
  import subprocess
  m=self.module()
  for n in (0,2,-1,3,True,'private'):
   payload={'status':'ok','published':True,'readbackVerified':True,'skippedCount':1,'watchlistCount':3,
            'incrementalCount':n,'incrementalCodes':['private']}
   with patch.object(m,'_run_child',return_value=subprocess.CompletedProcess([],0,json.dumps(payload),'')):
    out=m.run_stage('forward',[],True)
    self.assertEqual(out.get('incrementalCount'),n if type(n) is int and 0<=n<=2 else None)
    self.assertNotIn('private',str(out))
    self.assertNotIn('incrementalCount',m.run_stage('news',[],True))
 def test_forward_asof_only_for_verified_full_publication(self):
  import subprocess
  m=self.module(); stamp='2026-12-13T16:17:00+08:00'
  good={'status':'ok','published':True,'readbackVerified':True,'skippedCount':0,'asOf':stamp}
  for changes in ({},{'readbackVerified':False},{'skippedCount':1},{'published':False},
                  {'asOf':stamp+' private'},{'asOf':None}):
   child=subprocess.CompletedProcess([],0,json.dumps({**good,**changes}), '')
   with self.subTest(changes=changes),patch.object(m,'_run_child',return_value=child):
    out=m.run_stage('forward',[],True)
    self.assertEqual(out.get('asOf'),None if changes else stamp)
    self.assertEqual(out['published'],changes.get('published',True))
    self.assertNotIn('asOf',m.run_stage('news',[],True))
 def test_only_failed_notices_expose_safe_raw_category(self):
  import io,subprocess
  m=self.module()
  for raw,allowed in [('official_notice_window_mismatch',True),('official_notice_subject_ambiguous',True),
                      ('calendar_dates_incomplete',True),('calendar_dates_incomplete\nprivate',False),
                      ('official_notice_private',False),([],False),(None,False)]:
   def child(cmd,env):
    failed=env['DASHBOARD_DIAGNOSTICS_STAGE']=='notices'
    payload={'status':'error' if failed else 'ok','published':not failed,'rawCategory':raw}
    if failed: payload['category']='official_notice_coverage_incomplete'
    return subprocess.CompletedProcess(cmd,2 if failed else 0,json.dumps(payload),'private stderr')
   with self.subTest(raw=raw),patch.dict(m.os.environ,{},clear=True),patch.object(m,'_run_child',side_effect=child),patch('sys.stderr',io.StringIO()) as err:
    result=m.run_refresh(True)
    self.assertEqual(result['status'],'error')
    for name,stage in result['stages'].items():
     expected=allowed and name=='notices'
     self.assertEqual('rawCategory' in stage,expected)
     if expected:self.assertEqual(stage['rawCategory'],raw)
    suffix=f' raw={raw}' if allowed else ''
    self.assertRegex(err.getvalue().splitlines()[0],r'^\[stage\] notices status=error category=invalid_data elapsed=\d+\.\ds'+suffix+'$')
    self.assertNotIn('private',err.getvalue()+json.dumps(result))
 def test_only_retained_forward_exposes_whitelisted_step_and_raw(self):
  import io,subprocess
  m=self.module()
  retained={'status':'skipped','category':'provider_failed','published':False,'retainedPrevious':True,
            'readbackVerified':True,'retainedAsOf':'2026-09-10T18:05:00+08:00','watchlistCount':1,'usableCount':1}
  good={'failedStep':'forward_doc','rawCategory':'official_notice_response_shape_invalid'}
  for fields,expected in [(good,good),({},{}),({'failedStep':'forward_index'}, {'failedStep':'forward_index'}),
      ({'failedStep':'forward_doc\nprivate','rawCategory':'official_notice_response_failed_private'},{}),
      ({'failedStep':[],'rawCategory':{}},{})]:
   def child(cmd,env):
    payload={**retained,**fields} if env['DASHBOARD_DIAGNOSTICS_STAGE']=='forward' else {'status':'ok','published':True,**good}
    return subprocess.CompletedProcess(cmd,0,json.dumps(payload),'private body')
   with self.subTest(fields=fields),patch.dict(m.os.environ,{},clear=True),patch.object(m,'_run_child',side_effect=child),patch('sys.stderr',io.StringIO()) as err:
    stages=m.run_refresh(True)['stages']
    self.assertEqual(stages['forward']['status'],'skipped')
    for name,stage in stages.items():
     self.assertEqual({k:stage[k] for k in good if k in stage},expected if name=='forward' else {})
    suffix=''.join(f' {key}={expected[k]}' for k,key in [('failedStep','step'),('rawCategory','raw')] if k in expected)
    self.assertRegex(err.getvalue().splitlines()[4],r'^\[stage\] forward status=skipped category=provider_failed elapsed=\d+\.\ds'+suffix+'$')
    self.assertNotIn('private',err.getvalue()+json.dumps(stages))
 def test_cli_initial_failure_does_not_print_exception(self):
  import io
  m=self.module();out=io.StringIO()
  with patch.object(m,'run_refresh',side_effect=RuntimeError('synthetic_private')),patch('sys.argv',['refresh','--publish']),patch('sys.stdout',out):
   self.assertEqual(m.main(),2)
  self.assertEqual(json.loads(out.getvalue())['status'],'error');self.assertNotIn('synthetic_private',out.getvalue())
 def test_news_and_evaluations_continue_on_notice_failure(self):
  m=self.module();called=[]
  def stage(name,args,publish):
   called.append(name)
   if name=='notices':return {'status':'error','category':'source_unavailable'}
   return {'status':'ok','published':publish}
  with patch.object(m,'run_stage',side_effect=stage): r=m.run_refresh(False)
  self.assertEqual(called,['notices','quotes','technical','news','forward','recommendations'])
  self.assertEqual(r['stages']['forward']['status'],'ok')
  self.assertFalse(r['published']);self.assertEqual(r['status'],'error')
 def test_dryrun_passed_to_every_stage_no_ai_entry(self):
  m=self.module();calls=[]
  def stage(name,args,publish):calls.append((name,args,publish));return {'status':'ok','published':False}
  with patch.object(m,'run_stage',side_effect=stage): r=m.run_refresh(False)
  self.assertEqual(len(calls),6);self.assertTrue(all(not x[2] for x in calls));self.assertFalse(r['published'])
  self.assertTrue(all('codex' not in str(x).lower() and 'plus_strategy_worker' not in str(x) for x in calls))
 def test_public_basis_and_formal_notices_do_not_require_mx_data(self):
  m=self.module();calls=[]
  def stage(name,args,publish):calls.append((name,args));return {'status':'ok','published':False}
  with patch.object(m,'run_stage',side_effect=stage):m.run_refresh(False)
  commands=dict(calls)
  self.assertEqual(commands['forward'],['scripts/personal_dividend_refresh_sync.py'])
  from types import SimpleNamespace
  for name in ('notices','forward','news'):
   with patch.dict(m.os.environ,{},clear=True),patch.object(m,'_run_child',return_value=SimpleNamespace(returncode=0,stdout='{"status":"ok","published":false}')) as child:
    result=m.run_stage(name,['synthetic.py'],False)
    self.assertNotIn('MX_APIKEY',child.call_args.args[1])
    self.assertEqual(result['status'],'ok')
 def test_actual_readonly_stage_audit_ok_is_accepted_but_never_publish(self):
  m=self.module()
  from types import SimpleNamespace
  payload=SimpleNamespace(returncode=0,stdout='{"status":"audit_ok","coverageComplete":true,"published":false}')
  with patch.object(m,'_run_child',return_value=payload):
   dry=m.run_stage('quotes',['scripts/personal_market_snapshot_sync.py'],False)
   publish=m.run_stage('quotes',['scripts/personal_market_snapshot_sync.py'],True)
  self.assertEqual(dry['status'],'ok')
  self.assertFalse(dry['published'])
  self.assertEqual(publish['status'],'error')
 def test_stage_exception_preserves_success_and_finishes_partial_health(self):
  m=self.module()
  from dashboard_refresh_health import HealthReporter
  class MemoryHealth(HealthReporter):
   def __init__(self):super().__init__(adapter=object());self.emitted=[]
   def emit(self):self.emitted.append(json.loads(json.dumps(self.payload)))
  import subprocess
  for failure in (RuntimeError('synthetic_private_detail'),subprocess.TimeoutExpired('synthetic_private_command',0.1)):
   with self.subTest(failure=type(failure).__name__):
    health=MemoryHealth();called=[]
    def stage(name,args,publish):
     called.append(name)
     if name=='news':raise failure
     return {'status':'ok','category':'complete','published':True,'stored':3}
    try:
     with patch.object(m,'run_stage',side_effect=stage):result=m.run_refresh(True,health)
    except Exception:
     self.fail('independent news exception escaped and abandoned later stages/health')
    self.assertEqual(called,['notices','quotes','technical','news','forward','recommendations'])
    for name in ('notices','quotes','technical','forward','recommendations'):
     self.assertEqual(result['stages'][name],{'status':'ok','category':'complete','published':True,'stored':3})
    self.assertEqual(result['stages']['news']['status'],'error')
    if isinstance(failure,subprocess.TimeoutExpired):self.assertEqual(result['stages']['news']['category'],'stage_timeout')
    self.assertEqual(result['status'],'error');self.assertFalse(result['published'])
    self.assertTrue(result['healthPublished']);self.assertEqual(health.emitted[-1]['status'],'partial')
    self.assertIsNotNone(health.emitted[-1]['finishedAt'])
    self.assertNotIn('synthetic_private',json.dumps(result)+json.dumps(health.emitted))
 def test_real_news_timeout_stops_descendant_and_continues_to_final_health(self):
  import os,signal,subprocess,tempfile,time
  m=self.module()
  from dashboard_refresh_health import HealthReporter
  class MemoryHealth(HealthReporter):
   def emit(self):pass
  health=MemoryHealth(adapter=object());real_stage=m.run_stage;real_run=subprocess.run
  with tempfile.TemporaryDirectory(dir=Path.home()) as directory:
   root=Path(directory);pidfile=root/'pid';late=root/'late';child=root/'synthetic.py'
   grandchild=f'import time;from pathlib import Path;time.sleep(0.8);Path({str(late)!r}).write_text("late");time.sleep(30)'
   child.write_text('import subprocess,sys,time\nfrom pathlib import Path\n'
    f'p=subprocess.Popen([sys.executable,"-c",{grandchild!r}])\n'
    f'Path({str(pidfile)!r}).write_text(str(p.pid))\ntime.sleep(30)\n')
   called=[]
   def stage(name,args,publish):
    called.append(name)
    return real_stage(name,[str(child)],publish) if name=='news' else {'status':'ok','published':True}
   # The run shim gives the pre-fix literal 900-second timeout the same short
   # test deadline. The fixed implementation uses the patched policy constant.
   def short_run(*args,**kwargs):kwargs['timeout']=0.4;return real_run(*args,**kwargs)
   try:
    before=time.monotonic()
    with patch.object(m,'STAGE_TIMEOUT_SECONDS',0.4,create=True),patch.object(m.subprocess,'run',side_effect=short_run),patch.object(m,'run_stage',side_effect=stage):
     result=m.run_refresh(True,health)
    self.assertLess(time.monotonic()-before,3)
    self.assertTrue(pidfile.exists(),'synthetic descendant must start before the timeout')
    self.assertEqual(called,['notices','quotes','technical','news','forward','recommendations'])
    self.assertEqual(result['stages']['news'],{'status':'error','category':'stage_timeout','published':False})
    self.assertEqual(result['stages']['forward']['status'],'ok')
    self.assertEqual(health.payload['status'],'partial');self.assertIsNotNone(health.payload['finishedAt'])
    self.assertFalse(result['published']);self.assertEqual(result['status'],'error')
    time.sleep(1)
    self.assertFalse(late.exists(),'timed-out stage descendant survived and executed a late side effect')
   finally:
    if pidfile.exists():
     try:os.kill(int(pidfile.read_text()),signal.SIGKILL)
     except ProcessLookupError:pass
 def test_malformed_stage_result_cannot_abandon_later_stages(self):
  m=self.module()
  for malformed in (None,[],{}, {'status':'running','published':False}):
   with self.subTest(kind=type(malformed).__name__):
    called=[]
    def stage(name,args,publish):
     called.append(name)
     return malformed if name=='news' else {'status':'ok','published':False}
    try:
     with patch.object(m,'run_stage',side_effect=stage):result=m.run_refresh(False)
    except Exception:self.fail('malformed stage result abandoned refresh finalization')
    self.assertEqual(called,['notices','quotes','technical','news','forward','recommendations'])
    self.assertEqual(result['stages']['news'],{'status':'error','category':'stage_response_or_execution_failed','published':False})
    self.assertEqual(result['status'],'error');self.assertEqual(result['stages']['forward']['status'],'ok')
 def test_publish_is_true_only_when_every_stage_confirms(self):
  m=self.module()
  with patch.object(m,'run_stage',return_value={'status':'ok','published':False}): r=m.run_refresh(True)
  self.assertFalse(r['published']);self.assertEqual(r['status'],'error')
 def test_real_child_success_exit_failure_and_invalid_json_stay_sanitized(self):
  m=self.module()
  for publish in (False,True):
   code=('import json,os,sys;assert "MX_APIKEY" not in os.environ;'
         f'assert {repr("--publish" if publish else "--dry-run")} in sys.argv;'
         f'print(json.dumps({{"status":"ok","published":{publish},"stored":2,"private":"synthetic_private_payload"}}))')
   with patch.dict(m.os.environ,{'MX_APIKEY':'synthetic_never_forwarded'}):
    result=m.run_stage('quotes',['-c',code],publish)
   self.assertEqual(result,{'status':'ok','category':'complete','published':publish,'stored':2})
  for code in ('print("synthetic_private_non_json")',
               'import sys;print(\'{"status":"ok","published":true}\');sys.exit(2)'):
   result=m.run_stage('news',['-c',code],True)
   self.assertEqual(result['status'],'error');self.assertNotIn('synthetic_private',json.dumps(result))
 def test_final_health_write_failure_is_not_claimed_as_full_success(self):
  m=self.module()
  from dashboard_refresh_health import HealthReporter
  class UnavailableFinalHealth(HealthReporter):
   def emit(self):
    if self.payload['finishedAt'] is not None:raise RuntimeError('synthetic_private_health')
  health=UnavailableFinalHealth(adapter=object())
  with patch.object(m,'run_stage',return_value={'status':'ok','published':True}):result=m.run_refresh(True,health)
  self.assertEqual(len(result['stages']),6);self.assertTrue(all(s['published'] for s in result['stages'].values()))
  self.assertEqual(result['status'],'error');self.assertFalse(result['healthPublished'])
  self.assertNotIn('synthetic_private_health',json.dumps(result))
if __name__=='__main__':unittest.main()
