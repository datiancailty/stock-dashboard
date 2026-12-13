"""Synthetic-only runtime boundary tests for public forward sync."""
from _test_paths import SCRIPTS
import unittest
from types import SimpleNamespace
from datetime import datetime
from unittest.mock import Mock, patch, mock_open
from pathlib import Path
from urllib.parse import urlparse, parse_qs
import copy, sys
from threading import Barrier, Event
from test_public_forward_basis import row, report, ASOF, STOCKS

def index_note(doc=None):
 doc=doc or report('公司计划不派发现金红利。')
 return {'art_code':doc['id'],'title':doc['title'],'notice_date':doc['date'],
         'codes':[{'stock_code':'600000','short_name':'合成甲'}]}

def index_page(notes=None, **changes):
 notes=[index_note()] if notes is None else notes
 return {'list':notes,'page_size':100,'total_hits':len(notes),'page_index':1,**changes}

def content_page(doc=None, **changes):
 doc=doc or report('公司计划不派发现金红利。')
 return {'success':1,'data':{'art_code':doc['id'],'notice_title':doc['title'],
         'notice_date':doc['date'],'security':[{'stock':'600000'}],
         'notice_content':doc['pages'][0],'page_size':1,'page_index':1,**changes}}

# Exercise collect itself but replace every network and evidence-file boundary.
# No real adapter import, private-runtime stat/mkdir, file write or credential read.
def offline_collect(mod, indexes=None, contents=None, table=None, now=ASOF, stocks=STOCKS):
 indexes=copy.deepcopy(indexes or [index_page()]);contents=copy.deepcopy(contents or [content_page()])
 table=table or [row()]
 def response(url):
  if 'datacenter-web.' in url:return {'success':True,'result':{'data':table,'pages':1,'count':len(table)}}
  params=parse_qs(urlparse(url).query);page=int(params['page_index'][0])
  if callable(contents):return contents(params['art_code'][0],page)
  return contents[params['art_code'][0]][page-1] if isinstance(contents,dict) else contents[page-1]
 if isinstance(indexes,list) and len(stocks)>1:
  by_code=dict(zip((s['code'] for s in stocks),indexes,strict=True))
  indexes=lambda code,page:by_code[code]
 adapter=SimpleNamespace(safe_curl_json=Mock(side_effect=response),fetch_notice_page=Mock(side_effect=indexes))
 root=Mock();root.is_symlink.return_value=False
 with patch.dict(sys.modules,{'part4_official_announcement_sync':adapter}), \
      patch.object(mod,'_private_evidence_root',return_value=root), \
      patch('tempfile.mkdtemp',return_value='/synthetic-only/evidence'), \
      patch.object(Path,'chmod'),patch.object(mod.os,'open',return_value=42), \
      patch.object(mod.os,'fdopen',mock_open()):
  result=mod.collect(stocks,datetime.fromisoformat(now))
 return result,adapter
from test_public_forward_basis import row, report, ASOF, STOCKS
class SyncTests(unittest.TestCase):
 def setUp(self):
  from pathlib import Path
  self.assertTrue((SCRIPTS / 'personal_public_forward_sync.py').exists(),'public sync not implemented')
  import personal_public_forward_sync as mod
  self.mod=mod
 def test_transport_failure_retries_same_page_in_document_order(self):
  from part4_official_announcement_sync import SyncError
  first=report('公司计划不派发现金红利。')
  second={**first,'id':'AN202608260000000002'}
  calls=[]
  def fetch(aid,page):
   calls.append((aid,page))
   if aid==first['id']:
    if page==2 and calls.count((aid,page))==1:raise SyncError('official_notice_transport_failed')
    return content_page(first,page_size=2,page_index=page,notice_content=f'第{page}页')
   return content_page(second)
  (_,docs,meta),_=offline_collect(self.mod,indexes=[index_page([index_note(first),index_note(second)])],contents=fetch)
  self.assertEqual([p for aid,p in calls if aid==first['id']],[1,2,2])
  self.assertEqual([p for aid,p in calls if aid==second['id']],[1])
  self.assertEqual([d['id'] for d in docs],[first['id'],second['id']])
  self.assertTrue(meta['coverageComplete'])
 def test_empty_retries_only_bound_page_once(self):
  for recovered in (False,True):
   calls=[]
   def fetch(aid,page):
    calls.append(page)
    text='first' if page==1 else 'second' if recovered and calls.count(2)==2 else ' '
    return content_page(page_size=2,page_index=page,notice_content=text)
   (rows,docs,meta),_=offline_collect(self.mod,contents=fetch)
   self.assertEqual(calls,[1,2,2])
   if recovered:self.assertEqual(docs[0]['pages'],['first','second'])
   else:self.assertEqual((rows,docs,set(meta['skippedCodes'])),([],[],{'600000'}))
 def test_skipped_stock_cannot_hide_conflicting_table_identity(self):
  with self.assertRaisesRegex(ValueError,'forward_basis_public_identity_invalid'):
   offline_collect(self.mod,table=[{**row(),'SECUCODE':'000002.SZ'}],contents=[content_page(notice_content='')])
 def test_malformed_curl_body_is_not_a_transport_failure(self):
  import dashboard_http as adapter
  for body in ('{','[]'):
   with self.subTest(body=body),patch.object(adapter.subprocess,'run',return_value=SimpleNamespace(returncode=0)),patch.object(Path,'read_text',return_value=body),patch.object(adapter.time,'sleep'):
    with self.assertRaisesRegex(adapter.SyncError,'official_notice_response_shape_invalid'):
     adapter.safe_curl_json('https://example.invalid/')
 def test_three_index_scans_and_documents_overlap_but_merge_in_input_order(self):
  self.assertEqual(self.mod.FORWARD_WORKERS,3)
  codes=['600003','600001','600002']
  stocks=[{'code':c,'name':'合成甲'} for c in codes]
  table=[{**row(),'SECURITY_CODE':c,'SECUCODE':c+'.SH'} for c in codes]
  indexes=Barrier(3,timeout=5);documents=Barrier(3,timeout=5);last=Event()
  def index(code,page):
   indexes.wait()
   return index_page([{**index_note(),'art_code':'AN202608'+code,'codes':[{'stock_code':code}]}])
  def fetch(aid,page):
   code=aid[-6:];documents.wait()
   if code==codes[-1]:last.set()
   else:self.assertTrue(last.wait(5))
   return content_page(art_code=aid,security=[{'stock':code}])
  (rows,docs,meta),_=offline_collect(self.mod,indexes=index,contents=fetch,stocks=stocks,table=table)
  self.assertEqual([d['code'] for d in docs],codes)
  self.assertEqual(list(meta['indexCoverage']),codes)
  self.assertEqual((meta['indexPages'],meta['reportDocuments']),(3,3))
 def test_incomplete_index_discards_stock_before_document_fetch(self):
  stocks=[*STOCKS,{'code':'600001','name':'合成乙'}]
  other={**index_note(),'art_code':'AN202608260000000030','codes':[{'stock_code':'600001'}]}
  for category,failed_page in [('official_notice_transport_failed',1),('official_notice_response_failed',2)]:
   with self.subTest(category=category):
    def index(code,page):
     if code=='600000':return index_page()
     if page==failed_page:raise self.mod.SyncError(category)
     return index_page([other],page_size=1,total_hits=2)
    (rows,docs,meta),adapter=offline_collect(self.mod,indexes=index,stocks=stocks,
      table=[row(),{**row(),'SECURITY_CODE':'600001','SECUCODE':'600001.SH'}])
    self.assertEqual(([r['SECURITY_CODE'] for r in rows],[d['code'] for d in docs]),(['600000'],['600000']))
    self.assertEqual((meta['skippedCodes'],list(meta['indexCoverage'])),(['600001'],['600000']))
    self.assertEqual(adapter.safe_curl_json.call_count,2) # table and healthy document only
 def test_partial_index_mixed_publish_retains_only_failed_stock(self):
  self._check_mixed_publish('index')
 def test_document_response_failure_retains_only_failed_stock(self):
  self._check_mixed_publish('doc')
 def _check_mixed_publish(self,failure):
  import tempfile
  import personal_dividend_refresh_sync as refresh
  from test_confirmed_dividend_basis import coverage
  from test_dividend_retention import NOW,stored
  stocks=[*STOCKS,{'code':'600001','name':'合成乙'}];stamp=NOW.isoformat()
  old=stored()['stocks'][0]['forwardBasis']
  state={'600000':{},'600001':{'forwardBasis':copy.deepcopy(old)}}
  def index(code,page):
   if code=='600000':return index_page()
   if failure=='doc':return index_page([{**index_note(),'art_code':'AN202608260000000030','codes':[{'stock_code':code}]}])
   if page==2:raise self.mod.SyncError('official_notice_response_failed')
   return index_page([{**index_note(),'codes':[{'stock_code':code}]}],page_size=1,total_hits=2)
  def content(aid,page):
   if aid=='AN202608260000000030':raise self.mod.SyncError('official_notice_response_failed')
   return content_page()
  def forward(watchlist,moment):
   return offline_collect(self.mod,indexes=index,contents=content,stocks=watchlist,now=moment.isoformat(),
     table=[row(),{**row(),'SECURITY_CODE':'600001','SECUCODE':'600001.SH'}])[0]
  def rpc(w,c,t,name,body):
   if name=='personal_get_part4_v4':return {'stocks':[{'code':code,**copy.deepcopy(values)} for code,values in state.items()]}
   field={'personal_sync_forward_basis':'forwardBasis','personal_sync_confirmed_dividends':'confirmedBasis'}[name]
   for record in body['p_records']:state[record['code']][field]={k:v for k,v in record.items() if k!='code'}
   return {'stored':len(body['p_records'])}
  bridge=Mock();bridge.load_private_session.return_value=(None,{},'synthetic')
  bridge.private_watchlist.return_value=[SimpleNamespace(**s) for s in stocks];bridge.private_rpc.side_effect=rpc
  actual=Mock(return_value=([],[],{'asOf':stamp,'confirmedCoverage':dict(coverage([],stamp),codes=list(state))}))
  with tempfile.TemporaryDirectory() as folder:
   out=refresh.sync(adapter=bridge,publish=True,now=NOW,collect_forward=forward,collect_actual=actual,evidence_root=Path(folder).resolve())
  self.assertEqual((out['skippedCount'],out['category'],out['readbackVerified']),(1,'fallback_used',True))
  self.assertEqual(state['600001']['forwardBasis'],old)
  self.assertEqual((state['600000']['forwardBasis']['status'],state['600000']['forwardBasis']['asOf']),('ready',stamp))
  self.assertTrue(all(s['confirmedBasis']['asOf']==stamp for s in state.values()))
  self.assertEqual([c.args[3] for c in bridge.private_rpc.call_args_list],
                   ['personal_get_part4_v4','personal_sync_forward_basis','personal_sync_confirmed_dividends','personal_get_part4_v4'])
 def test_collection_errors_identify_the_six_steps_without_changing_category(self):
  def bad_doc(aid,page):raise self.mod.SyncError('official_notice_response_shape_invalid')
  for step,kwargs,category in [
     ('forward_table',{'table':[row(),row()]},'forward_basis_public_duplicate_row'),
     ('forward_index',{'indexes':[index_page(total_hits=2)]},'forward_basis_public_index_page_incomplete'),
     ('forward_doc',{'contents':bad_doc},'official_notice_response_shape_invalid')]:
   with self.subTest(step=step):
    with self.assertRaisesRegex((ValueError,self.mod.SyncError),category) as raised:offline_collect(self.mod,**kwargs)
    self.assertEqual(getattr(raised.exception,'step',None),step)
  empty={'success':True,'result':{'pages':0,'count':0,'data':[]}}
  for step,pages in [('confirmed_table',0),('confirmed_f10',1),('confirmed_600938',2)]:
   with self.subTest(step=step):
    adapter=Mock();error=self.mod.SyncError('official_notice_response_failed')
    adapter.safe_curl_json.side_effect=[empty]*pages+[error]
    adapter.fetch_notice_page.side_effect=error
    with self.assertRaises(self.mod.SyncError) as raised:
     self.mod.collect_confirmed([{'code':'600938'}],datetime.fromisoformat(ASOF),public_adapter=adapter,official_codes=('600938',))
    self.assertIs(raised.exception,error);self.assertEqual(getattr(error,'step',None),step)
 def test_index_shape_and_local_io_errors_propagate(self):
  for category in ('official_notice_response_shape_invalid','official_notice_local_io_failed'):
   with self.subTest(category=category),self.assertRaisesRegex(self.mod.SyncError,category):
    offline_collect(self.mod,indexes=[self.mod.SyncError(category)])
 def test_retryable_failures_share_one_retry_per_page(self):
  from part4_official_announcement_sync import SyncError
  own=index_note();other={**own,'art_code':'AN202608260000000030','codes':[{'stock_code':'000002'}]}
  for failures in [('transport','empty'),('empty','transport'),('transport','transport'),('response','response')]:
   with self.subTest(failures=failures):
    calls=[]
    def fetch(aid,page):
     calls.append((aid,page))
     if aid==other['art_code']:return content_page(art_code=aid,security=[{'stock':'000002'}])
     failure=failures[calls.count((aid,page))-1]
     if failure!='empty':raise SyncError(f'official_notice_{failure}_failed')
     return content_page(notice_content=' ')
    (rows,docs,meta),_=offline_collect(self.mod,indexes=[index_page([own]),index_page([other])],contents=fetch,
        table=[row(),{**row(),'SECURITY_CODE':'000002','SECUCODE':'000002.SZ'}],stocks=[*STOCKS,{'code':'000002','name':'合成乙'}])
    self.assertCountEqual(calls,[(own['art_code'],1),(own['art_code'],1),(other['art_code'],1)])
    self.assertEqual(([r['SECURITY_CODE'] for r in rows],[d['code'] for d in docs],meta['skippedCodes']),
                     (['000002'],['000002'],['600000']))
 def test_local_io_and_semantic_failures_are_not_retried(self):
  from part4_official_announcement_sync import SyncError
  for category in ('official_notice_local_io_failed','forward_basis_public_notice_invalid'):
   calls=[]
   def fetch(aid,page):
    calls.append((aid,page))
    if category=='official_notice_local_io_failed':raise SyncError(category)
    return content_page(notice_content='',notice_date='2000-01-01')
   with self.subTest(category=category),self.assertRaisesRegex((SyncError,ValueError),category):
    offline_collect(self.mod,contents=fetch)
   self.assertEqual(len(calls),1)
 def test_mixed_batch_discards_whole_stock_but_checks_other_summary(self):
  good=index_note();bad={**good,'art_code':'AN202608260000000029'}
  other={**good,'art_code':'AN202608260000000030','codes':[{'stock_code':'000002'}]}
  kwargs=dict(stocks=[*STOCKS,{'code':'000002','name':'合成乙'}],
              table=[row(),{**row(),'SECURITY_CODE':'000002','SECUCODE':'000002.SZ'}])
  def fetch(aid,page):
   data=content_page(art_code=aid)
   if aid==bad['art_code']:data['data']['notice_content']=''
   if aid==other['art_code']:data['data']['security']=[{'stock':'000002'}]
   return data
  indexes=[index_page([good,bad]),index_page([other])]
  (rows,docs,meta),_=offline_collect(self.mod,indexes=indexes,contents=fetch,**kwargs)
  self.assertEqual([r['SECURITY_CODE'] for r in rows],['000002'])
  self.assertEqual([d['id'] for d in docs],[other['art_code']])
  self.assertEqual(meta['skippedCodes'],['600000'])
  # A parent-tagged subsidiary-only summary leaves a genuine coverage hole.
  title='合成乙:子公司股份有限公司2026年半年度报告摘要'
  indexes[1]=index_page([{**other,'title':title}])
  def foreign(aid,page):
   data=fetch(aid,page)
   if aid==other['art_code']:
    data['data'].update(notice_title=title,notice_content=title.split(':')[1]+'。证券代码：000003。')
   return data
  with self.assertRaisesRegex(ValueError,'report_coverage_incomplete'):
   offline_collect(self.mod,indexes=indexes,contents=foreign,**kwargs)
 def test_collector_requires_strict_bound_page_metadata(self):
  for change in [{'page_size':None},{'total_hits':2},{'page_index':2},{'page_size':True}]:
   with self.subTest(index=change),self.assertRaisesRegex(ValueError,'forward_basis_public_'):
    offline_collect(self.mod,indexes=[index_page(**change)])
  for change in [{'page_index':2},{'notice_title':'合成乙:2025年半年度报告摘要'},
                 {'security':[{'stock':'000001'}]}]:
   with self.subTest(content=change),self.assertRaisesRegex(ValueError,'forward_basis_public_'):
    offline_collect(self.mod,contents=[content_page(**change)])
  note=index_note();note['codes']=[{'stock_code':'000001'}]
  with self.assertRaisesRegex(ValueError,'forward_basis_public_'):
   offline_collect(self.mod,indexes=[index_page([note])])
 def test_collector_excludes_proven_other_issuer_not_body_conflicts(self):
  foreign=index_note();foreign.update(art_code='AN2026082100000009',title='合成子公司:2026年半年度报告摘要')
  subsidiary={'stock_code':'000002','short_name':'合成子公司'}
  for securities in [[subsidiary],[*index_note()['codes'],subsidiary]]:
   with self.subTest(securities=securities):
    foreign['codes']=securities
    try:
     (rows,docs,meta),adapter=offline_collect(self.mod,indexes=[index_page([foreign,index_note()])])
    except ValueError as error:self.fail(f'proven other issuer should be excluded: {error}')
    self.assertEqual([d['id'] for d in docs],[index_note()['art_code']])
    self.assertEqual(meta.get('excludedOtherIssuerIndexRows'),1)
    self.assertEqual(meta.get('excludedOtherIssuerNotices'),[
     {'code':'600000','id':foreign['art_code'],'issuerCode':'000002','reason':'index_title_identifies_other_issuer'}])
    self.assertEqual(adapter.safe_curl_json.call_count,2)
    self.assertEqual(self.mod.basis.build_records(rows,docs,STOCKS,ASOF)[0]['status'],'ready')
  with self.assertRaisesRegex(ValueError,'report_coverage_incomplete'):
   offline_collect(self.mod,indexes=[index_page([foreign])])
  # Target-bound index/content cannot be reclassified just to hide a bad body.
  doc=report('公司计划不派发现金红利。');doc['pages'][0]='证券代码：000002。'+doc['pages'][0]
  (rows,docs,_),_=offline_collect(self.mod,contents=[content_page(doc)])
  with self.assertRaisesRegex(ValueError,'body_identity_conflict'):
   self.mod.basis.build_records(rows,docs,STOCKS,ASOF)
 def test_collector_parent_prefix_does_not_relabel_embedded_issuer(self):
  for title in ['合成甲:合成子公司股份有限公司2026年半年度报告摘要',
                '合成甲:合成甲关于披露合成子公司2026年半年度报告摘要的公告']:
   with self.subTest(title=title):
    foreign=index_note();foreign.update(art_code='AN2026082100000009',title=title,
     codes=[*index_note()['codes'],{'stock_code':'000002','short_name':'合成子公司'}])
    try:(rows,docs,meta),adapter=offline_collect(self.mod,indexes=[index_page([foreign,index_note()])])
    except ValueError as error:self.fail(f'explicit embedded other issuer should be excluded: {error}')
    self.assertEqual([d['id'] for d in docs],[index_note()['art_code']])
    self.assertEqual(meta.get('excludedOtherIssuerIndexRows'),1)
    self.assertEqual(meta['excludedOtherIssuerNotices'][0]['issuerCode'],'000002')
    self.assertEqual(adapter.safe_curl_json.call_count,2)
 def test_parent_only_index_needs_explicit_legal_title_and_body_subject(self):
  own=report('公司计划不派发现金红利。')
  foreign=copy.deepcopy(own);foreign.update(id='AN2026082100000009',title='合成甲:合成子公司股份有限公司2026年半年度报告摘要')
  foreign['pages']=['合成子公司股份有限公司2026年半年度报告摘要。证券代码：000002。'+own['pages'][0]]
  contents={d['id']:[content_page(d)] for d in [own,foreign]}
  (rows,docs,meta),adapter=offline_collect(self.mod,indexes=[index_page([index_note(foreign),index_note(own)])],contents=contents)
  self.assertEqual([d['id'] for d in docs],[own['id']])
  self.assertEqual(adapter.safe_curl_json.call_count,3) # foreign body must be fetched, never guessed away
  self.assertEqual(meta['excludedOtherIssuerIndexRows'],1)
  exclusion=meta['excludedOtherIssuerNotices'][0]
  self.assertEqual((exclusion['issuerCode'],exclusion['reason']),('000002','index_legal_title_and_body_identify_other_issuer'))
  self.assertEqual(len(exclusion['contentSha256']),64)
  self.assertEqual(exclusion['collection']['index']['title'],foreign['title'])
  self.assertEqual(self.mod.basis.build_records(rows,docs,STOCKS,ASOF)[0]['status'],'ready')
  with self.assertRaisesRegex(ValueError,'report_coverage_incomplete'):
   offline_collect(self.mod,indexes=[index_page([index_note(foreign)])],contents=contents)
  # Without the legal title, matching cover, or a single foreign main code,
  # retain the document for fail-closed identity/coverage validation.
  for change in ['own_title','wrong_cover','mixed_codes','own_body_code','period_mismatch']:
   with self.subTest(change=change):
    bad=copy.deepcopy(foreign)
    if change=='own_title':bad['title']=own['title']
    if change=='wrong_cover':bad['pages'][0]=bad['pages'][0].replace('合成子公司股份有限公司','合成其他公司股份有限公司')
    if change=='mixed_codes':bad['pages'][0]+='证券代码：600000。'
    if change=='own_body_code':bad['pages'][0]=bad['pages'][0].replace('000002','600000')
    if change=='period_mismatch':bad['pages'][0]=bad['pages'][0].replace('2026年半年度报告摘要','2025年半年度报告摘要')
    altered={own['id']:[content_page(own)],bad['id']:[content_page(bad)]}
    (_,retained,metadata),_=offline_collect(self.mod,indexes=[index_page([index_note(bad),index_note(own)])],contents=altered)
    self.assertEqual(len(retained),2);self.assertEqual(metadata['excludedOtherIssuerIndexRows'],0)
 def test_collector_retains_contiguous_api_chunk_receipts(self):
  parts=[content_page(page_size=2,notice_content='第一段'),content_page(page_size=2,page_index=2,notice_content='第二段')]
  (rows,docs,meta),adapter=offline_collect(self.mod,contents=parts)
  self.assertEqual(docs[0]['pages'],['第一段','第二段'])
  receipt=docs[0].get('collection',{})
  self.assertEqual(receipt.get('apiTextPageCount'),2)
  self.assertEqual([p['requestedPage'] for p in receipt.get('pages',[])],[1,2])
  self.assertEqual(receipt.get('index',{}).get('title'),index_note()['title'])
  self.assertTrue(all(len(p['contentSha256'])==64 for p in receipt['pages']))
 def test_future_unrelated_index_row_is_excluded_not_evidence(self):
  future=index_note();future.update(art_code='AN2026091000000002',title='合成甲H股公告-翌日披露表格',notice_date='2026-09-10')
  (rows,docs,meta),adapter=offline_collect(self.mod,indexes=[index_page([future,index_note()])])
  self.assertEqual(meta.get('excludedFutureIndexRows'),1)
  self.assertEqual([d['id'] for d in docs],[index_note()['art_code']])
  self.assertEqual(adapter.safe_curl_json.call_count,2)
  doc=report('公司计划不派发现金红利。');doc['date']='2026-09-10'
  with self.assertRaisesRegex(ValueError,'forward_basis_public_notice_future'):
   self.mod.basis.build_records(rows,[doc],STOCKS,ASOF)
 def test_collector_midyear_report_alias_reaches_current_basis(self):
  doc=report('本次中期每股派发现金红利人民币0.37元（含税）。')
  doc['title']='合成甲:2026年中期报告摘要'
  doc['pages'][0]='证券代码：600000 合成甲2026年中期报告摘要。'+doc['pages'][0]
  (rows,docs,meta),_=offline_collect(self.mod,indexes=[index_page([index_note(doc)])],contents=[content_page(doc)])
  result=self.mod.basis.build_records(rows,docs,STOCKS,ASOF)[0]
  self.assertEqual(result['status'],'ready');self.assertEqual(result['components']['interim']['amount'],.37)
  self.assertEqual(meta['indexCoverage']['600000']['latestInterimSummaryYear'],2026)
  broken=copy.deepcopy(docs);broken[0]['pages'][0]=broken[0]['pages'][0].replace('合成甲2026年中期报告摘要','合成甲2025年中期报告摘要')
  with self.assertRaisesRegex(ValueError,'body_identity_conflict'):
   self.mod.basis.build_records(rows,broken,STOCKS,ASOF)
 def test_collector_proves_latest_known_without_calendar_rollover(self):
  doc=report('公司计划不派发现金红利。');doc.update(title='合成甲:2025年半年度报告摘要',date='2025-08-21')
  for now in ['2026-07-01T09:00:00+08:00','2027-01-01T09:00:00+08:00']:
   with self.subTest(now=now):
    (rows,docs,meta),_=offline_collect(self.mod,indexes=[index_page([index_note(doc)])],contents=[content_page(doc)],now=now)
    result=self.mod.basis.build_records(rows,docs,STOCKS,now)[0]
    self.assertEqual((result['status'],result['amount']),('ready',.88))
    self.assertEqual(result['components']['interim']['year'],2025)
    self.assertEqual(meta.get('basisPolicy'),'latest_known_annual_plus_latest_known_interim')
    self.assertTrue(meta.get('indexCoverage'))
 def test_collector_latest_period_proof_independent_of_table_success(self):
  annual=index_note();annual.update(art_code='AN2026032000000002',title='合成甲:2025年年度报告摘要',notice_date='2026-03-20')
  old=row('2024-12-31','8.8','董事会决议通过','2025-03-20')
  with self.assertRaisesRegex(ValueError,'forward_basis_public_annual_coverage_incomplete'):
   offline_collect(self.mod,indexes=[index_page([index_note(),annual])],table=[old])
  full=index_note();full.update(art_code='AN2026082100000002',title='合成甲:2026年半年度报告')
  historic=index_note();historic.update(title='合成甲:2025年半年度报告摘要',notice_date='2025-08-21')
  with self.assertRaisesRegex(ValueError,'forward_basis_public_report_coverage_incomplete'):
   offline_collect(self.mod,indexes=[index_page([full,historic])])
 def test_collection_clock_and_coverage_are_real_not_replay_asof(self):
  before=datetime.now(self.mod.BJ)
  (_,_,meta),_=offline_collect(self.mod)
  after=datetime.now(self.mod.BJ)
  self.assertIsNotNone(meta.get('startedAt'));self.assertIsNotNone(meta.get('completedAt'))
  started=datetime.fromisoformat(meta['startedAt']);completed=datetime.fromisoformat(meta['completedAt'])
  self.assertTrue(before<=started<=completed<=after)
  self.assertTrue(meta['startedAt'].endswith('+08:00'));self.assertTrue(meta['completedAt'].endswith('+08:00'))
  self.assertEqual(meta.get('sourceCoverage',{}).get('tableReportDateFrom'),'2024-01-01')
  self.assertEqual(meta.get('sourceCoverage',{}).get('asOf'),ASOF)
  self.assertEqual(meta.get('sourceCoverage',{}).get('securityCount'),len(STOCKS))
 def test_confirmed_collector_is_read_only_all_history_and_index_content_bound(self):
  self.assertTrue(callable(getattr(self.mod,'collect_confirmed',None)),'independent confirmed collector missing')
  from test_confirmed_dividend_basis import row as paid_row, notice as paid_notice
  import confirmed_dividend_basis as confirmed
  doc=paid_notice();table=[paid_row()]
  urls=[]
  def get(url):
   urls.append(url)
   if 'datacenter-web.' in url:return {'success':True,'result':{'data':table,'pages':1,'count':1}}
   if 'securities/api/' in url:return {'success':True,'result':{'data':[{**table[0],'ASSIGN_PROGRESS':'实施方案','PAY_CASH_DATE':table[0]['EX_DIVIDEND_DATE']}],'pages':1,'count':1}}
   return content_page(doc)
  bridge=SimpleNamespace(safe_curl_json=Mock(side_effect=get),fetch_notice_page=Mock(return_value=index_page([index_note(doc)])))
  with patch.object(self.mod.os,'open',side_effect=AssertionError('no evidence runtime writes')):
   rows,docs,meta=self.mod.collect_confirmed(STOCKS,datetime.fromisoformat(ASOF),public_adapter=bridge,official_codes=('600000',))
  self.assertNotIn('REPORT_DATE',parse_qs(urlparse(urls[0]).query)['filter'][0])
  self.assertEqual(meta['confirmedCoverage']['scope'],'all_distribution_history')
  self.assertEqual(meta['confirmedCoverage']['rowCount'],1)
  self.assertEqual(meta['confirmedCoverage']['asOf'],ASOF)
  self.assertEqual(docs[0]['collection']['boundary'],'eastmoney_index_and_content_response')
  self.assertEqual(confirmed.build_confirmed_records(rows,STOCKS,ASOF,coverage=meta['confirmedCoverage'],notices=docs)[0]['amount'],.47881)
 def test_confirmed_collection_does_not_fetch_old_text_when_payment_is_explicit(self):
  from test_confirmed_dividend_basis import row as paid_row, notice as paid_notice
  import confirmed_dividend_basis as confirmed
  current=paid_row();old=paid_row(report='1999-12-31',payment='2000-07-10',notice='2000-07-03')
  doc=paid_notice();old_doc=paid_notice(report='1999-12-31',payment='2000-07-10',published='2000-07-03')
  urls=[]
  def get(url):
   urls.append(url)
   if 'datacenter-web.' in url:return {'success':True,'result':{'data':[current,old],'pages':1,'count':2}}
   if 'securities/api/' in url:return {'success':True,'result':{'data':[{**r,'ASSIGN_PROGRESS':'实施方案','PAY_CASH_DATE':r['EX_DIVIDEND_DATE']} for r in [current,old]],'pages':1,'count':2}}
   self.assertNotIn(old_doc['id'],url,'old paid record must not trigger old full-text request')
   return content_page(doc)
  bridge=SimpleNamespace(safe_curl_json=Mock(side_effect=get),fetch_notice_page=Mock(return_value=index_page([index_note(doc),index_note(old_doc)])))
  rows,docs,meta=self.mod.collect_confirmed(STOCKS,datetime.fromisoformat(ASOF),public_adapter=bridge,official_codes=('600000',))
  result=confirmed.build_confirmed_records(rows,STOCKS,ASOF,coverage=meta['confirmedCoverage'],notices=docs,payment_rows=meta['paymentRows'])[0]
  self.assertEqual(result['amount'],.47881)
  self.assertEqual(len(urls),3)
  self.assertEqual(len(docs),1)
 def test_evidence_root_is_release_independent_and_rejects_unsafe_paths(self):
  self.assertEqual(self.mod.EVIDENCE_ROOT,Path.home()/'.hermes/workspace/stock-dashboard-private-runtime')
  import tempfile
  with tempfile.TemporaryDirectory() as tmp:
   parent=Path(tmp).resolve();root=parent/'private-runtime'
   with patch.dict('os.environ',{'GITHUB_ACTIONS':'true','DASHBOARD_RUNTIME_DIR':str(root)},clear=True):
    self.assertEqual(self.mod._private_evidence_root(),root)
   with patch.dict('os.environ',{},clear=True), patch.object(self.mod,'EVIDENCE_ROOT',root):
    self.assertEqual(self.mod._private_evidence_root(),root)
    self.assertEqual(root.stat().st_mode & 0o777,0o700)
    root.chmod(0o755)
    with self.assertRaisesRegex(ValueError,'forward_basis_evidence_path_invalid'):self.mod._private_evidence_root()
    root.chmod(0o700)
   link=parent/'link';link.symlink_to(root,target_is_directory=True)
   for path in [link,link/'nested']:
    with patch.dict('os.environ',{},clear=True),patch.object(self.mod,'EVIDENCE_ROOT',path),self.assertRaisesRegex(ValueError,'forward_basis_evidence_path_invalid'):
     self.mod._private_evidence_root()
 def test_confirmed_payment_source_uses_full_paginated_f10_report_not_latest_ten(self):
  from test_confirmed_dividend_basis import row as paid_row, notice as paid_notice
  import confirmed_dividend_basis as confirmed
  current=paid_row();old=paid_row(report='1999-12-31',payment='2000-07-10',notice='2000-07-03');doc=paid_notice()
  payments=[{**r,'ASSIGN_PROGRESS':'实施方案','PAY_CASH_DATE':r['EX_DIVIDEND_DATE']} for r in [current,old]]
  urls=[]
  def get(url):
   urls.append(url)
   if 'datacenter-web.' in url:return {'success':True,'result':{'data':[current,old],'pages':1,'count':2}}
   if 'securities/api/data/' in url:return {'success':True,'result':{'data':payments,'pages':1,'count':2}}
   if 'emweb.securities.' in url:return {'fhyx':payments[:1]} # PageAjax is a truncated view.
   return content_page(doc)
  bridge=SimpleNamespace(safe_curl_json=Mock(side_effect=get),fetch_notice_page=Mock(return_value=index_page([index_note(doc)])))
  rows,docs,meta=self.mod.collect_confirmed(STOCKS,datetime.fromisoformat(ASOF),public_adapter=bridge,official_codes=('600000',))
  result=confirmed.build_confirmed_records(rows,STOCKS,ASOF,coverage=meta['confirmedCoverage'],notices=docs,payment_rows=meta['paymentRows'])[0]
  self.assertEqual(result['amount'],.47881)
  self.assertTrue(any('reportName=RPT_F10_DIVIDEND_MAIN' in u and 'securities/api/' in u for u in urls))
 def test_default_confirmed_batch_including_600938_uses_only_table_and_f10(self):
  from test_confirmed_dividend_basis import row as paid_row
  import confirmed_dividend_basis as confirmed
  stocks=[{'code':str(600000+i)} for i in range(27)]+[{'code':'600938'}]
  table=[dict(paid_row(),SECURITY_CODE=s['code'],SECUCODE=s['code']+'.SH') for s in stocks]
  table.append(dict(paid_row('2026-06-30','2026-10-16','8.1324','2026-10-09'),SECURITY_CODE='600938',SECUCODE='600938.SH'))
  payments=[dict(r,ASSIGN_PROGRESS='实施方案',PAY_CASH_DATE=r['EX_DIVIDEND_DATE'],
                 IMPL_PLAN_PROFILE='10派'+r['PRETAX_BONUS_RMB']+'元') for r in table]
  adapter=Mock()
  adapter.safe_curl_json.side_effect=[{'success':True,'result':{'data':data,'pages':1,'count':len(data)}} for data in (table,payments)]
  adapter.fetch_notice_page.side_effect=self.mod.SyncError('official_notice_transport_failed')
  rows,docs,meta=self.mod.collect_confirmed(stocks,datetime.fromisoformat('2026-12-13T16:17:00+08:00'),public_adapter=adapter)
  adapter.fetch_notice_page.assert_not_called()
  self.assertEqual((adapter.safe_curl_json.call_count,meta['indexPages'],docs),(2,0,[]))
  records=confirmed.build_confirmed_records(rows,stocks,meta['asOf'],coverage=meta['confirmedCoverage'],notices=docs,payment_rows=meta['paymentRows'])
  self.assertEqual(sum(r['status']=='ready' for r in records),28)
  oil=next(r for r in records if r['code']=='600938')
  self.assertEqual(oil['amount'],1.29205)
  self.assertEqual([(v['paymentDate'],v['amount']) for v in oil['components']],[('2026-07-10',.47881),('2026-10-16',.81324)])
 def test_structured_confirmed_default_does_not_require_generic_notice_fulltext(self):
  from test_confirmed_dividend_basis import row as paid_row
  r=paid_row()
  def get(url):
   data=[r] if 'datacenter-web.' in url else [{**r,'ASSIGN_PROGRESS':'实施方案','PAY_CASH_DATE':r['EX_DIVIDEND_DATE']}]
   return {'success':True,'result':{'data':data,'pages':1,'count':1}}
  bridge=SimpleNamespace(safe_curl_json=Mock(side_effect=get),fetch_notice_page=Mock(side_effect=AssertionError('generic fulltext not required')))
  rows,docs,meta=self.mod.collect_confirmed(STOCKS,datetime.fromisoformat(ASOF),public_adapter=bridge)
  self.assertEqual(docs,[])
  self.assertEqual(meta['indexPages'],0)
if __name__=='__main__':unittest.main()
