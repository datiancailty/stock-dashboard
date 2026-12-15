#!/usr/bin/env python3
"""Collect forward + implemented cash independently before guarded publication.

Default is dry-run. Unknown forward is never backfilled with actual cash: the
separate confirmedBasis is selected and labelled by the UI. No AI/MX or trades.
"""
from __future__ import annotations
import argparse,json,os,re,stat,sys,tempfile
from pathlib import Path
from datetime import datetime
from collections import Counter
from functools import partial
from zoneinfo import ZoneInfo
from dashboard_private_session import runtime_dir
import personal_public_forward_sync as collector
import public_forward_basis as forward_basis
import confirmed_dividend_basis as confirmed_basis
BJ=ZoneInfo('Asia/Shanghai')

def isolated_forward_records(rows,docs,stocks,as_of,*,incremental=None):
    """Keep strict parsing; isolate only reviewed unusable evidence per issuer.

    A future-dated notice is not available at this as-of. Never change its
    date or reuse any of that issuer's forward numerator. The caller still
    requires independently verified cash before publishing the null marker.
    """
    reasons={'forward_basis_public_notice_body_identity_conflict':'public_report_identity_quarantined',
             'forward_basis_public_notice_future':'public_notice_after_asof'}
    codes={s['code'] for s in stocks}
    incremental=incremental or {}
    if not incremental.keys()<=codes or any(e['code']!=c for c,events in incremental.items() for e in events):
        raise ValueError('forward_basis_public_identity_invalid')
    if any(r.get('SECURITY_CODE') not in codes for r in rows) or any(d.get('code') not in codes for d in docs):
        raise ValueError('forward_basis_public_identity_invalid')
    try:
        cached=[e for events in incremental.values() for e in events]
        return forward_basis.build_records(rows,docs,stocks,as_of,cached_reports=cached),[]
    except ValueError as error:
        if str(error) not in reasons:raise
    # A first quarantinable error must not hide later rows or reports.
    # Validate original items independently; discard these partial results.
    by_code={s['code']:s for s in stocks}
    for row in rows:
        try:
            forward_basis.build_records([row],[],[by_code[row['SECURITY_CODE']]],as_of)
        except ValueError as error:
            if str(error) not in reasons:raise
    # The full builder already validated as_of. Inspect reports directly so
    # a future table row cannot short-circuit the report's strict checks.
    today=datetime.fromisoformat(as_of.replace('Z','+00:00')).astimezone(BJ).date()
    for doc in docs:
        try:
            forward_basis.report_evidence(doc,codes,today.year,today.isoformat())
        except ValueError as error:
            if str(error) not in reasons:raise
    records=[];quarantined=[]
    for stock in stocks:
        code=stock['code'];indexes=[i for i,r in enumerate(rows) if r.get('SECURITY_CODE')==code]
        try:
            batch=forward_basis.build_records([rows[i] for i in indexes],
                    [d for d in docs if d.get('code')==code],[stock],as_of,cached_reports=incremental.get(code,()))
        except ValueError as error:
            if str(error) not in reasons:raise
            # An explicit negative marker, using the Hosted nullable DTO contract.
            # No amounts, periods or source evidence from the disputed report survive.
            reason=reasons[str(error)]
            batch=[{'code':code,'asOf':as_of,'amount':None,'status':'missing','reason':reason,
                    'components':{kind:{'year':None,'kind':kind,'amount':None,'status':'missing',
                      'reason':reason,'amount_scope':'unknown','published_at':None,'source':None,'evidence':[]}
                      for kind in ('annual','interim')}}]
            quarantined.append(code)
        # Restore table provenance to the ORIGINAL complete input, not the subset.
        seen_sources=set()
        for record in batch:
            for component in record.get('components',{}).values():
                for source in [component.get('source'),*component.get('evidence',[])]:
                    if not isinstance(source,dict) or id(source) in seen_sources:continue
                    seen_sources.add(id(source))
                    if source.get('field',{}).get('provider')!='eastmoney_public_dividend_table':continue
                    index=source.get('row_index')
                    if type(index) is not int or not 0<=index<len(indexes) or source['field'].get('raw')!=rows[indexes[index]]:
                        raise ValueError('dividend_source_index_invalid')
                    source['row_index']=indexes[index]
        records.extend(batch)
    return records,quarantined

def _source_failure_categories(error):
    """Only acquisition/response failures qualify; never local I/O/auth/writes."""
    import subprocess
    if isinstance(error,(TimeoutError,subprocess.TimeoutExpired)):return 'timeout','timeout'
    if isinstance(error,json.JSONDecodeError):return 'json_decode_error','invalid_data'
    raw=getattr(error,'category',str(error) if isinstance(error,ValueError) else None)
    return _named_source_failure(raw)


def _named_source_failure(raw):
    if type(raw) is not str:return None
    if raw in {'official_notice_transport_failed','official_notice_response_failed','official_notice_response_shape_invalid',
               'forward_basis_public_provider_failed','confirmed_public_provider_failed'}:
        return raw,'provider_failed'
    # Exact reviewed availability/response/coverage failures only. Categories
    # that also encode identity/date/title conflicts (e.g. notice_incomplete,
    # notice_pages_invalid, index_invalid, coverage_incomplete) stay strict.
    if raw in {
        'dividend_forward_scan_incomplete','dividend_actual_scan_incomplete',
        'forward_basis_public_pagination_invalid',
        'forward_basis_public_page_incomplete','forward_basis_public_index_metadata_invalid',
        'forward_basis_public_index_page_incomplete','forward_basis_public_report_coverage_incomplete',
        'forward_basis_public_annual_coverage_incomplete',
        'confirmed_public_pagination_incomplete','confirmed_public_payment_source_invalid',
        'confirmed_public_payment_pagination_incomplete','confirmed_public_index_incomplete',
        'confirmed_public_index_window_incomplete',
    }:
        return raw,'invalid_data'
    return None


def forward_diagnostics(step,raw):
    """Only reviewed literals may cross the child JSON and Actions log boundaries."""
    fields={}
    if type(step) is str and step in ('forward_table','forward_index','forward_doc','confirmed_table','confirmed_f10','confirmed_600938'):
        fields['failedStep']=step
    if type(raw) is str and (raw in ('timeout','json_decode_error') or _named_source_failure(raw)):
        fields['rawCategory']=raw
    return fields


def source_failure(error):
    categories=_source_failure_categories(error)
    return categories[1] if categories else None


def missing_forward(as_of,reason):
    return {'asOf':as_of,'amount':None,'status':'missing','reason':reason,
            'components':{k:{'year':None,'kind':k,'amount':None,'status':'missing','reason':reason,
                             'amount_scope':'unknown','published_at':None,'source':None,'evidence':[]}
                          for k in ('annual','interim')}}


def saved_stocks(adapter,session,stocks):
    back=adapter.private_rpc(*session,'personal_get_part4_v4',{})
    codes={s['code'] for s in stocks}
    saved=back.get('stocks') if isinstance(back,dict) else None
    if (not isinstance(saved,list) or len(saved)!=len(codes) or
        any(not isinstance(s,dict) or not isinstance(s.get('code'),str) for s in saved) or {s['code'] for s in saved}!=codes):
        raise ValueError('dividend_retained_coverage_invalid')
    return saved


def retained_basis(adapter,session,stocks,moment,category,*,saved=None):
    """Verify existing authenticated values without loading a writer or retimestamping.

    This is degraded acquisition, NOT a successful publication. The existing
    Part3 projector and trading freshness gates still decide downstream use.
    """
    import math
    codes={s['code'] for s in stocks}
    if saved is None:saved=saved_stocks(adapter,session,stocks)
    stamps=[]
    for stock in saved:
        manual=stock.get('forwardBasisOverride')
        forward=stock.get('forwardBasis') or {}
        actual=stock.get('confirmedBasis') or {}
        basis=({'amount':manual,'asOf':stock.get('forwardOverrideAsOf')} if manual is not None else
               forward if isinstance(forward,dict) and forward.get('status')=='ready' else
               actual if isinstance(actual,dict) and actual.get('status')=='ready' else {})
        amount=basis.get('amount')
        if isinstance(amount,bool) or not isinstance(amount,(int,float)) or not math.isfinite(amount) or amount<0:
            raise ValueError('dividend_retained_basis_invalid')
        stamp=basis.get('asOf')
        try:
            if not isinstance(stamp,str):raise ValueError()
            parsed=datetime.fromisoformat(stamp.replace('Z','+00:00'))
            if parsed.tzinfo is None or parsed>moment:raise ValueError()
        except (AttributeError,TypeError,ValueError):raise ValueError('dividend_retained_time_invalid') from None
        stamps.append((parsed,stamp))
    return {'status':'skipped','category':category,
            'published':False,'retainedPrevious':True,'readbackVerified':True,
            'skippedCount':len(codes),
            'watchlistCount':len(codes),'usableCount':len(codes),'retainedAsOf':min(stamps)[1],
            'source':'eastmoney_public','mxInvoked':False,'aiInvoked':False,'private_payload_not_emitted':True}


def sync(*,adapter=None,publish=False,now=None,collect_forward=None,collect_actual=None,evidence_root=None,retain_previous=False):
    if adapter is None:
        import part4_official_announcement_sync as adapter
    worker,config,token=adapter.load_private_session()
    stocks=[{'code':s.code,'name':s.name} for s in adapter.private_watchlist(worker,config,token)]
    moment=now or datetime.now(BJ)
    # Injected two-argument collectors supply their own inputs. The live
    # collector and skip paths share one read, separate from write verification.
    saved=None
    if collect_forward is None:
        saved=saved_stocks(adapter,(worker,config,token),stocks)
        collect_forward=partial(collector.collect,previous={s['code']:s.get('forwardBasis') for s in saved})
    try:
        rows,docs,meta=collect_forward(stocks,moment)
        if not isinstance(meta,dict) or meta.get('coverageComplete') is not True:raise ValueError('dividend_forward_scan_incomplete')
        codes={s['code'] for s in stocks}
        skips=meta.get('skippedCodes',[])
        if (not isinstance(skips,list) or any(not isinstance(c,str) or c not in codes for c in skips)
            or len(set(skips))!=len(skips) or len(codes)!=len(stocks) or not 1<=len(stocks)<=50
            or any(not isinstance(c,str) or not re.fullmatch(r'\d{6}',c) for c in codes)):
            raise ValueError('dividend_skipped_codes_invalid')
        fresh_codes=codes-set(skips)
        fresh=[s for s in stocks if s['code'] in fresh_codes]
        if skips and (not isinstance(rows,list) or not isinstance(docs,list) or any(
            not isinstance(item,dict) or item.get(key) not in fresh_codes
            for items,key in ((rows,'SECURITY_CODE'),(docs,'code')) for item in items)):
            raise ValueError('dividend_skipped_inputs_invalid')
        actual_rows,actual_docs,actual_meta=(collect_actual or collector.collect_confirmed)(stocks,moment)
        if not isinstance(actual_meta,dict) or not isinstance(actual_meta.get('confirmedCoverage'),dict) or actual_meta['confirmedCoverage'].get('complete') is not True:
            raise ValueError('dividend_actual_scan_incomplete')
    except Exception as error:
        categories=_source_failure_categories(error)
        if not retain_previous or categories is None:raise
        raw,mapped=categories
        result=retained_basis(adapter,(worker,config,token),stocks,moment,mapped,saved=saved)
        result.update(forward_diagnostics(getattr(error,'step',None),raw))
        step=f" step={result['failedStep']}" if 'failedStep' in result else ''
        line=f'[forward] retained_fallback{step} raw={raw} category={mapped}'
        print(line,file=sys.stderr,flush=True)
        # The parent captures child stderr. This is the Actions run summary,
        # not the raw job log; append only the same reviewed diagnostic.
        summary=os.environ.get('GITHUB_STEP_SUMMARY')
        if os.environ.get('GITHUB_ACTIONS')=='true' and summary:
            try:
                with open(summary,'a',encoding='utf-8') as stream:print(line,file=stream)
            except (OSError,ValueError):pass  # Summary availability cannot change retention.
        return result
    # One observation boundary for both scans, even if collection crosses midnight.
    as_of=moment.isoformat(timespec='seconds')
    incremental=meta.get('incremental',{})
    records,quarantined=isolated_forward_records(rows,docs,fresh,as_of,incremental=incremental) if fresh else ([],[])
    actual_asof=actual_meta['asOf']
    actual=confirmed_basis.build_confirmed_records(actual_rows,stocks,actual_asof,
            coverage=actual_meta.get('confirmedCoverage'),notices=actual_docs,payment_rows=actual_meta.get('paymentRows',[]))
    if skips:
        if saved is None:saved=saved_stocks(adapter,(worker,config,token),stocks)
        previous={s['code']:s for s in saved}
        for stock in stocks:
            code=stock['code']
            if code not in skips:continue
            if 'forwardBasis' not in previous[code]:raise ValueError('dividend_retained_basis_invalid')
            basis=previous[code]['forwardBasis']
            if basis is None or basis==missing_forward(None,'not_collected'):
                basis=missing_forward(as_of,'public_report_unavailable')
            else:
                if not isinstance(basis,dict) or basis.get('status') not in ('ready','missing','negated','ambiguous','conflict'):
                    raise ValueError('dividend_retained_basis_invalid')
                stamp=basis.get('asOf')
                try:
                    if not isinstance(stamp,str):raise ValueError()
                    parsed=datetime.fromisoformat(stamp.replace('Z','+00:00'))
                    if parsed.tzinfo is None or parsed>moment:raise ValueError()
                except (TypeError,ValueError):raise ValueError('dividend_retained_time_invalid') from None
            records.append({'code':code,**basis})
    ready_cash={r['code'] for r in actual if r.get('status')=='ready'}
    if any(code not in ready_cash for code in quarantined):raise ValueError('dividend_quarantine_without_confirmed_cash')
    codes={s['code'] for s in stocks}
    if any(len(batch)!=len(codes) or {r.get('code') for r in batch}!=codes for batch in (records,actual)):
        raise ValueError('dividend_coverage_incomplete')
    root=Path(evidence_root or runtime_dir() or collector.EVIDENCE_ROOT)
    if any(p.is_symlink() for p in (root,*root.parents)):raise ValueError('dividend_evidence_path_invalid')
    root.mkdir(parents=True,mode=0o700,exist_ok=True)
    info=root.stat()
    if info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)!=0o700:raise ValueError('dividend_evidence_path_invalid')
    folder=Path(tempfile.mkdtemp(prefix='confirmed-dividend-',dir=root))
    fd=os.open(folder/'normalized-inputs.json',os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    with os.fdopen(fd,'w') as f:json.dump({'rows':actual_rows,'documents':actual_docs,'metadata':actual_meta,'records':actual},f,ensure_ascii=False,allow_nan=False)
    if publish:
        secret=adapter.part4_writer_secret(worker,config)
        try:
            for name,stamp,batch in [('personal_sync_forward_basis',as_of,records),('personal_sync_confirmed_dividends',actual_asof,actual)]:
                written=adapter.private_rpc(worker,config,token,name,{'p_as_of':stamp,'p_records':batch,'p_writer_secret':secret})
                if not isinstance(written,dict) or type(written.get('stored')) is not int or written['stored']!=len(codes):
                    raise ValueError('dividend_write_unconfirmed')
            back=adapter.private_rpc(worker,config,token,'personal_get_part4_v4',{})
            if not isinstance(back,dict) or not isinstance(back.get('stocks'),list) or len(back['stocks'])!=len(codes):
                raise ValueError('dividend_readback_mismatch')
            for field,batch in [('forwardBasis',records),('confirmedBasis',actual)]:
                expected={r['code']:{k:v for k,v in r.items() if k!='code'} for r in batch}
                observed={s.get('code'):s.get(field) for s in back['stocks']}
                canonical=lambda value:json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)
                if canonical(observed)!=canonical(expected):raise ValueError('dividend_readback_mismatch')
        except Exception as error:
            from part4_official_announcement_sync import SyncError
            raise SyncError('forward_rpc_result_unknown') from error
    fc=dict(Counter(r['status'] for r in records));ac=dict(Counter(r['status'] for r in actual))
    usable={r['code'] for r in [*records,*actual] if r.get('status')=='ready'}
    return {'status':'ok','skippedCount':len(skips),'category':'fallback_used' if quarantined or skips else 'complete','quarantinedCount':len(quarantined),'published':publish,'readbackVerified':publish,'coverageComplete':True,'watchlistCount':len(codes),
      'incrementalCount':len(incremental.keys()-set(quarantined)),'readyCount':fc.get('ready',0),'statusCounts':fc,'confirmedReadyCount':ac.get('ready',0),'confirmedStatusCounts':ac,
      'usableCount':len(usable),'asOf':as_of,'confirmedAsOf':actual_asof,'source':'eastmoney_public',
      'mxInvoked':False,'aiInvoked':False,'private_payload_not_emitted':True}

def main():
    p=argparse.ArgumentParser(description=__doc__);g=p.add_mutually_exclusive_group()
    g.add_argument('--publish',action='store_true');g.add_argument('--dry-run',action='store_true');args=p.parse_args()
    try:
        result=sync(publish=args.publish,retain_previous=True)
        print(json.dumps(result,ensure_ascii=False));return 0
    except Exception as error:
        raw=getattr(error,'category',str(error) if isinstance(error,ValueError) else '')
        category=raw if isinstance(raw,str) and (raw=='forward_rpc_result_unknown' or re.fullmatch(r'(?:dividend|confirmed|forward_basis|data|hithink|worker|private|auth|hosted)_[a-z_]{1,100}',raw)) else 'dividend_refresh_failed'
        published=None if category=='forward_rpc_result_unknown' else False
        print(json.dumps({'status':'error','category':category,'published':published,'private_payload_not_emitted':True}));return 2
if __name__=='__main__':raise SystemExit(main())
