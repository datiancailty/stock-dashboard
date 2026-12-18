#!/usr/bin/env python3
"""Private six-stage dashboard refresh. Defaults to a read-only audit.

--publish uses the existing private writers and verified health RPCs only.
"""
from __future__ import annotations
import argparse,json,os,re,signal,subprocess,sys,time
from datetime import datetime,timedelta
from functools import partial
from pathlib import Path
from zoneinfo import ZoneInfo
from dashboard_refresh_health import HealthReporter,current_release,error_category
ROOT=Path(__file__).resolve().parents[1]
BJ=ZoneInfo('Asia/Shanghai')
STAGE_TIMEOUT_SECONDS=900

def _run_child(command,env):
 # A stage owns its process group: killing only Python can leave curl or other
 # descendants running after the orchestrator has already recorded a timeout.
 with subprocess.Popen(command,cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                       text=True,start_new_session=True) as child:
  try:stdout,stderr=child.communicate(timeout=STAGE_TIMEOUT_SECONDS)
  except BaseException:
   try:os.killpg(child.pid,signal.SIGKILL)
   except ProcessLookupError:pass
   child.wait(timeout=5)
   raise
  return subprocess.CompletedProcess(command,child.returncode,stdout,stderr)

def _stage_timeout(name,publish):
 # A deadline is not evidence that the forward writer rolled back.
 return {'status':'error','category':'stage_timeout','published':None if name=='forward' and publish else False}

def run_stage(name,args,publish,*,access_token=None):
 env=os.environ.copy()
 if access_token is not None:
  env['DASHBOARD_ACCESS_TOKEN']=access_token
  env.pop('DASHBOARD_PASSWORD',None)
 # Default Dashboard data jobs never receive MX credentials. Broker/account
 # integration lives in a separate VPS process and is not modified here.
 env.pop('MX_APIKEY',None)
 env['DASHBOARD_DIAGNOSTICS_STAGE']=name
 mode=[] if publish and name == 'notices' else ['--publish'] if publish else ['--dry-run']
 try:
  result=_run_child([sys.executable,*args,*mode],env)
  payload=json.loads(result.stdout)
  if not isinstance(payload,dict):raise ValueError()
  # Accept only documented sanitized aggregate stage summary; never pass payload
  # strings, exceptions, stderr or credentials to the combined output.
  accepted={'ok','dry_run','dry_run_ok'} | ({'audit_ok'} if not publish else set())
  ok=result.returncode==0 and payload.get('status') in accepted
  published=payload.get('published') is True
  category=payload.get('category','complete' if ok else 'stage_failed')
  if category not in ('forward_rpc_result_unknown','stage_failed'):category=error_category(category)
  if publish and not published:ok=False
  if ok and payload.get('fallbackReasons'):category='fallback_used'
  # Only the dividend producer may attest to a read-only last-good retention.
  # It remains skipped/not-published: never advances daily/Hosted success time.
  retained=(name=='forward' and result.returncode==0 and payload.get('status')=='skipped'
            and payload.get('published') is False and payload.get('retainedPrevious') is True
            and payload.get('readbackVerified') is True and type(payload.get('watchlistCount')) is int
            and 1<=payload['watchlistCount']<=50 and type(payload.get('usableCount')) is int
            and payload['usableCount']==payload['watchlistCount'])
  stamp=payload.get('retainedAsOf')
  if retained:
   if not isinstance(stamp,str) or not re.fullmatch(r'[0-9T:.+Z-]{20,40}',stamp):raise ValueError()
   old=datetime.fromisoformat(stamp.replace('Z','+00:00'))
   if old.tzinfo is None or old>datetime.now(BJ):raise ValueError()
  out={'status':'skipped' if retained else 'ok' if ok else 'error','category':category,'published':None if category=='forward_rpc_result_unknown' else published}
  if name=='notices' and not ok:
   from part4_official_announcement_sync import notice_diagnostics
   out.update(notice_diagnostics(payload.get('rawCategory')))
  if retained:
   from personal_dividend_refresh_sync import forward_diagnostics
   out.update(retainedPrevious=True,retainedAsOf=stamp)
   out.update(forward_diagnostics(payload.get('failedStep'),payload.get('rawCategory')))
  if name=='forward' and 'skippedCount' in payload:
   skipped=payload['skippedCount']
   if type(skipped) is not int or not 0<=skipped<=50:raise ValueError()
   out['skippedCount']=skipped
   count=payload.get('incrementalCount');total=payload.get('watchlistCount')
   if ok and type(count) is int and type(total) is int and 0<=count<=total-skipped and total<=50:
    out['incrementalCount']=count
   # The batch timestamp describes every forward record only without skips.
   if ok and published and payload.get('readbackVerified') is True and skipped==0:
    stamp=payload.get('asOf')
    if isinstance(stamp,str) and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\+08:00',stamp):
     out['asOf']=stamp
  if 'readbackVerified' in payload or 'verified' in payload:
   out['readbackVerified']=payload.get('readbackVerified') is True or payload.get('verified') is True
  source=payload.get('source')
  if isinstance(source,str) and source in {'hithink_snapshot','eastmoney_public_snapshot','hithink_daily','public_company_notice_index','eastmoney_public_dividend_table_and_official_reports','eastmoney_public','legacy_public_daily'}:out['source']=source
  for key in ('stored','watchlistCount','readyCount','missingCount','itemCount','recordCount','new','successfulBatchCount','confirmedReadyCount','usableCount'):
   value=payload.get(key)
   if type(value) is int and 0<=value<=100000:out[key]=value
  counts=payload.get('statusCounts')
  if isinstance(counts,dict) and set(counts)<= {'ready','missing','ambiguous','conflict','negated'} and all(type(v) is int and 0<=v<=50 for v in counts.values()):out['statusCounts']=counts
  return out
 except subprocess.TimeoutExpired:return _stage_timeout(name,publish)
 except Exception:return {'status':'error','category':'stage_response_or_execution_failed','published':False}

def run_refresh(publish=False,health_reporter=None):
 now=datetime.now(BJ);start=(now.date()-timedelta(days=34)).isoformat()
 commands={
 'notices':['scripts/part4_official_announcement_sync.py','sync','--from',start,'--to',now.date().isoformat(),'--include-implementation-dates'],
 'quotes':['scripts/personal_market_snapshot_sync.py'],
 'technical':['scripts/personal_technical_snapshot_sync.py'],
 'news':['scripts/personal_news_sync.py'],
 'forward':['scripts/personal_dividend_refresh_sync.py'],
 'recommendations':['scripts/personal_recommendation_eval_sync.py'],
 }
 stages={}
 stage_runner=run_stage
 if any(key in os.environ for key in ('DASHBOARD_PASSWORD','DASHBOARD_ACCESS_TOKEN','DASHBOARD_USERNAME')):
  import part4_official_announcement_sync as adapter
  session=adapter.load_private_session()
  token=session[2]
  if not isinstance(token,str) or not token or any(ord(c)<33 or ord(c)>126 for c in token):
   raise ValueError('private_session_invalid')
  # Only Actions consumes workflow commands; never echo a bearer to a local terminal.
  if os.environ.get('GITHUB_ACTIONS')=='true':
   print('::add-mask::'+token.replace('%','%25'),flush=True)
  stage_runner=partial(run_stage,access_token=token)
  if health_reporter is not None:health_reporter.session=session
 if health_reporter is not None:health_reporter.start()
 for name,args in commands.items():
  running={'status':'running','category':'running','published':False}
  if health_reporter is not None:health_reporter.stage(name,running)
  # Forward checks its own notice window, independently of Part 4.
  started=time.monotonic()
  try:
   value=stage_runner(name,args,publish)
   if not isinstance(value,dict) or value.get('status') not in ('ok','error','skipped'):raise ValueError()
   stages[name]=value
  except subprocess.TimeoutExpired:stages[name]=_stage_timeout(name,publish)
  except Exception:stages[name]={'status':'error','category':'stage_response_or_execution_failed','published':False}
  elapsed=time.monotonic()-started
  stage=stages[name];category=stage.get('category')
  if category not in ('stage_timeout','stage_failed','stage_response_or_execution_failed','forward_rpc_result_unknown'):
   category=error_category(category)
  detail=''
  if name=='notices' and 'rawCategory' in stage:
   detail+=f" raw={stage['rawCategory']}"
  if name=='forward':
   if 'failedStep' in stage:detail+=f" step={stage['failedStep']}"
   if 'rawCategory' in stage:detail+=f" raw={stage['rawCategory']}"
  print(f"[stage] {name} status={stage['status']} category={category} elapsed={elapsed:.1f}s{detail}",file=sys.stderr,flush=True)
  if health_reporter is not None:health_reporter.stage(name,stages[name])
 complete=all(s['status']=='ok' for s in stages.values())
 published=publish and complete and all(s.get('published') is True for s in stages.values())
 if publish and stages['forward'].get('skippedCount',0) and not all(s.get('readbackVerified') is True for s in stages.values()):
  published=False
 health_ok=health_reporter.finish(published and stages['forward'].get('skippedCount',0)==0) if health_reporter is not None else None
 return {'status':'ok' if complete and (not publish or published) and health_ok is not False else 'error','dryRun':not publish,'published':published,'stages':stages,'healthPublished':health_ok,'aiInvoked':False,'profileChanged':False}

def main():
 parser=argparse.ArgumentParser(description=__doc__)
 group=parser.add_mutually_exclusive_group();group.add_argument('--publish',action='store_true');group.add_argument('--dry-run',action='store_true')
 args=parser.parse_args()
 try:result=run_refresh(args.publish,HealthReporter(release=current_release()) if args.publish else None)
 except Exception:result={'status':'error','category':'refresh_failed'}
 print(json.dumps(result,ensure_ascii=False));return 0 if result['status']=='ok' else 2
if __name__=='__main__':raise SystemExit(main())
