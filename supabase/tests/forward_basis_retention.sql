-- Disposable EMPTY local database only: psql -X -f forward_basis_retention.sql
\set ON_ERROR_STOP on
create schema auth;
create schema extensions;
create role anon;
create role authenticated;
create role service_role;
create table auth.users(id uuid primary key);
create function auth.uid() returns uuid language sql stable as $$select '00000000-0000-4000-8000-000000000001'::uuid$$;
create function public.personal_current_user_is_active() returns boolean language sql as $$select true$$;
create function public.personal_get_part4() returns jsonb language sql as $$select '{}'::jsonb$$;
create function extensions.digest(text,text) returns bytea language sql as $$select sha256(convert_to($1,'UTF8')) where $2='sha256'$$;
create table public.personal_watchlist_items(owner_user_id uuid, stock_code text);
create table public.personal_part4_sync_writer_credentials(owner_user_id uuid, secret_sha256 text);
\ir ../staged/20260909020000_personal_forward_basis.sql
create temp table writer_before as select oid, proowner, proacl, prosecdef, proconfig from pg_proc
where oid='public.personal_sync_forward_basis(text,jsonb,text)'::regprocedure;
\ir ../staged/20261207010000_personal_forward_basis_retention.sql
do $$begin
  if exists(table writer_before except select oid, proowner, proacl, prosecdef, proconfig from pg_proc) then
    raise exception 'writer identity or privileges changed';
  end if;
end $$;

begin;
insert into auth.users values(auth.uid());
insert into public.personal_part4_sync_writer_credentials values(auth.uid(),encode(extensions.digest(repeat('x',40),'sha256'),'hex'));
insert into public.personal_watchlist_items values(auth.uid(),'000001');
do $$
declare
  t0 text := to_char((now()-interval '1 day') at time zone 'UTC','YYYY-MM-DD"T"HH24:MI:SS"Z"');
  t1 text := to_char(now() at time zone 'UTC','YYYY-MM-DD"T"HH24:MI:SS"Z"');
  c jsonb := '{"year":null,"amount":null,"status":"missing","reason":"not_collected","amount_scope":"unknown","published_at":null,"source":null,"evidence":[]}';
  saved jsonb := jsonb_build_object('code','000001','asOf',t0,'amount',null,'reason','not_collected','status','missing',
    'components',jsonb_build_object('annual',c || '{"kind":"annual"}', 'interim',c || '{"kind":"interim"}'));
  fresh jsonb := saved || jsonb_build_object('code','000002','asOf',t1);
  receipt jsonb;
  bad jsonb;
begin
  perform public.personal_sync_forward_basis(t0,jsonb_build_array(saved),repeat('x',40));
  update public.personal_forward_basis_snapshots set updated_at='2000-01-01Z' where stock_code='000001';
  insert into public.personal_watchlist_items values(auth.uid(),'000002');
  foreach bad in array array[saved || '{"reason":"changed"}', saved || '{"asOf":null}'] loop
    begin
      perform public.personal_sync_forward_basis(t1,jsonb_build_array(fresh,bad),repeat('x',40));
      raise exception 'bad carry accepted';
    exception when raise_exception then
      if sqlerrm not in ('forward_basis_retention_mismatch','forward_basis_record_shape_invalid') then raise; end if;
    end;
  end loop;
  begin
    perform public.personal_sync_forward_basis(t1,jsonb_build_array(saved,fresh || jsonb_build_object('asOf',t0)),repeat('x',40));
    raise exception 'absent row accepted';
  exception when raise_exception then
    if sqlerrm <> 'forward_basis_retention_mismatch' then raise; end if;
  end;
  if exists(select from public.personal_forward_basis_snapshots where stock_code='000002') then raise exception 'partial write'; end if;
  receipt := public.personal_sync_forward_basis(t1,jsonb_build_array(saved,fresh),repeat('x',40));
  if (receipt->>'stored')::int is distinct from 2 or not exists(select from public.personal_forward_basis_snapshots
      where stock_code='000001' and payload=saved-'code' and as_of=t0::timestamptz and updated_at='2000-01-01Z')
    or not exists(select from public.personal_forward_basis_snapshots where stock_code='000002' and payload=fresh-'code' and as_of=t1::timestamptz)
    then raise exception 'mixed snapshot incorrect'; end if;
end $$;
rollback;

-- A pre-reads an absent row and prepares its fallback before B publishes.
-- Reconnect for B; psql variables preserve A's stale input across sessions.
insert into auth.users values(auth.uid());
insert into public.personal_part4_sync_writer_credentials values(auth.uid(),encode(extensions.digest(repeat('x',40),'sha256'),'hex'));
insert into public.personal_watchlist_items values(auth.uid(),'000001');
select to_char(now() at time zone 'UTC','YYYY-MM-DD"T"HH24:MI:SS"Z"') as t1,
       to_char((now()-interval '1 hour') at time zone 'UTC','YYYY-MM-DD"T"HH24:MI:SS"Z"') as t0 \gset
with c(v) as (values ('{"year":null,"amount":null,"status":"missing","reason":"public_report_unavailable","amount_scope":"unknown","published_at":null,"source":null,"evidence":[]}'::jsonb))
select jsonb_build_object('code','000001','asOf',:'t1','amount',null,'status','missing','reason','public_report_unavailable',
  'components',jsonb_build_object('annual',v || '{"kind":"annual"}','interim',v || '{"kind":"interim"}')) as fallback
from c where not exists(select from public.personal_forward_basis_snapshots where owner_user_id=auth.uid() and stock_code='000001') \gset
\connect -
-- B inserts an unavailable snapshot legitimately: it still has no predecessor.
select jsonb_set(:'fallback'::jsonb,'{asOf}',to_jsonb(:'t0'::text)) as winner \gset
select public.personal_sync_forward_basis(:'t0',jsonb_build_array(:'winner'::jsonb),repeat('x',40));
\connect -
create temp table race as select :'t1'::text as t1, :'fallback'::jsonb as fallback, :'winner'::jsonb as winner, updated_at as stamp
from public.personal_forward_basis_snapshots where owner_user_id=auth.uid() and stock_code='000001';
do $$declare r race%rowtype; begin
  select * into strict r from race;
  begin
    perform public.personal_sync_forward_basis(r.t1,jsonb_build_array(r.fallback),repeat('x',40));
    raise exception 'stale pre-read overwrote winning snapshot';
  exception when raise_exception then
    if sqlerrm <> 'forward_basis_retention_mismatch' then raise; end if;
  end;
  -- An exact old unavailable payload may be carried repeatedly, not rewritten.
  for i in 1..2 loop
    perform public.personal_sync_forward_basis(r.t1,jsonb_build_array(r.winner),repeat('x',40));
  end loop;
  if not exists(select from public.personal_forward_basis_snapshots where owner_user_id=auth.uid() and stock_code='000001'
      and payload=r.winner-'code' and as_of=(r.winner->>'asOf')::timestamptz and updated_at=r.stamp) then
    raise exception 'winning snapshot changed';
  end if;
end $$;
