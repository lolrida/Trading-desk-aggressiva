-- Il ponte fra il desk e il telefono: un progetto Supabase, sempre acceso anche quando il desk o il PC non lo sono.
--
-- Le tabelle stanno nello schema trading_desk, che l'API non pubblica. L'unica porta è la funzione public.trading_desk:
-- senza un gettone valido non dice e non fa niente, e dei gettoni qui resta solo l'impronta.
-- I dati del desk arrivano già cifrati: la chiave ce l'hanno solo il desk e i dispositivi abbinati.
-- Dal telefono il desk si può soltanto fermare. Non esiste un comando per farlo ripartire né per mandare ordini.
-- Da qui passa anche la copia con cui il desk si sposta su un'altra macchina: cifrata, la apre solo chi ha il suo codice.
--
-- Si può rilanciare quando cambia, senza perdere niente. Per togliere tutto:
--   select cron.unschedule('trading-desk');
--   drop function public.trading_desk(text, text, jsonb);
--   drop schema trading_desk cascade;

create extension if not exists http with schema extensions;
create extension if not exists pg_cron with schema pg_catalog;

create schema if not exists trading_desk;
revoke all on schema trading_desk from public;

create table if not exists trading_desk.desk (
  one   boolean primary key default true check (one),      -- un ponte serve un desk solo
  hash  bytea not null,                                    -- impronta del gettone del desk
  push  text,                                              -- chiave pubblica con cui il desk firma le notifiche
  beat  timestamptz,                                       -- ultimo segno di vita
  bye   boolean not null default false,                    -- si è spento perché qualcuno glielo ha chiesto
  told  timestamptz,                                       -- quando i dispositivi sono stati avvisati del silenzio
  rev   bigint not null default 1                          -- cresce quando cambia un dispositivo
);
alter table trading_desk.desk add column if not exists place text;      -- la macchina su cui gira: due insieme farebbero ogni operazione due volte
create table if not exists trading_desk.doc (
  name  text primary key,
  v     bigint not null,
  body  text not null                                      -- cifrato: qui non lo può leggere nessuno
);
create table if not exists trading_desk.code (             -- codici di abbinamento: valgono una volta sola e scadono
  hash    bytea primary key,
  expires timestamptz not null,
  box     text not null                                    -- la chiave dei dati, chiusa con il codice: qui non si può aprire
);
create table if not exists trading_desk.phone (
  id    uuid primary key default gen_random_uuid(),
  hash  bytea not null unique,
  name  text not null,
  born  timestamptz not null default now(),
  seen  timestamptz not null default now(),
  box   text,                                              -- la busta del suo codice, finché non conferma di averla ricevuta
  sub   jsonb,                                             -- dove mandare le notifiche, se sono accese
  prefs jsonb not null default '{}'
);
alter table trading_desk.code add column if not exists phone uuid references trading_desk.phone on delete cascade;      -- il dispositivo che ha fatto l'invito: scollegato lui, i suoi inviti non valgono più
create table if not exists trading_desk.command (
  id    bigint generated always as identity primary key,
  kind  text not null check (kind in ('stop', 'test')),
  phone uuid references trading_desk.phone on delete set null,
  name  text not null,
  at    timestamptz not null default now(),
  taken timestamptz                                        -- quando il desk l'ha ricevuto
);
create table if not exists trading_desk.will (             -- «il desk non dà segni di vita»: la cifra e la firma il desk, parte da qui se lui tace
  phone   uuid primary key references trading_desk.phone on delete cascade,
  url     text not null,
  headers jsonb not null,
  body    bytea not null,
  expires timestamptz not null,
  tries   integer not null default 0,
  done    boolean not null default false
);
create table if not exists trading_desk.move (             -- il passaggio a un'altra macchina: chi ha il codice può prendere il posto del desk
  one     boolean primary key default true check (one),
  hash    bytea not null,                                  -- impronta del gettone che si ricava dal codice
  expires timestamptz not null,
  list    text,                                            -- l'elenco dei file della copia, cifrato come i pezzi
  at      timestamptz,                                     -- di quando è la copia
  asked   text,                                            -- la macchina nuova, quando è pronta e aspetta
  seen    timestamptz,                                     -- l'ultima volta che l'ha chiesto
  said    jsonb not null default '[]'                      -- a che punto è l'installazione, riga per riga
);
create table if not exists trading_desk.part (             -- i pezzi della copia: quelli che non cambiano non si rimandano
  id    bytea primary key,
  body  bytea not null
);
alter table trading_desk.part alter column body set storage external;   -- sono cifrati: provare a comprimerli è tempo perso
alter table trading_desk.desk enable row level security;
alter table trading_desk.doc enable row level security;
alter table trading_desk.code enable row level security;
alter table trading_desk.phone enable row level security;
alter table trading_desk.command enable row level security;
alter table trading_desk.will enable row level security;
alter table trading_desk.move enable row level security;
alter table trading_desk.part enable row level security;

create or replace function trading_desk.ts(t timestamptz) returns numeric
language sql immutable set search_path = '' as $$ select round(extract(epoch from t), 3) $$;

-- Le notifiche partono solo verso i servizi dei produttori di browser: accettare qualunque indirizzo farebbe del ponte un passacarte.
create or replace function trading_desk.push_host(url text) returns boolean
language sql immutable set search_path = '' as $$
  select coalesce(url ~ '^https://([a-z0-9-]+\.)*(push\.apple\.com|fcm\.googleapis\.com|push\.services\.mozilla\.com|notify\.windows\.com)/', false) $$;

create or replace function trading_desk.fail(status integer, why text) returns void
language plpgsql set search_path = '' as $$ begin raise exception using errcode = 'PT' || status, message = why; end $$;

-- Nel progetto può vivere anche altro, e il piano gratuito ha mezzo gigabyte in tutto: se lo spazio finisce, a rinunciare è la copia del desk.
create or replace function trading_desk.room() returns boolean
language sql set search_path = '' as $$
  select x.db < 450000000 and x.db - pg_catalog.pg_total_relation_size('trading_desk.part')      -- i pezzi si contano per quanto pesano: lo spazio di quelli cancellati si riusa, ma il file non si accorcia
    + 1.07 * (select coalesce(sum(length(p.body)), 0) from trading_desk.part p) < 400000000
  from (select pg_catalog.pg_database_size(pg_catalog.current_database()) as db) x $$;

-- La copia che serve per spostarsi, dalla parte del desk.
create or replace function trading_desk.pack(op text, body jsonb) returns json
language plpgsql set search_path = '' as $$
declare
  t timestamptz := clock_timestamp();
  few constant integer := 200;                             -- quanti pezzi si cancellano per volta: una chiamata ha tre secondi, e su un disco lento duecento megabyte non ci stanno
begin
  if (body->>'final')::boolean then                        -- è fermo per l'ultima copia: finché manda pezzi è vivo, e se si pianta a metà il telefono lo deve sapere
    update trading_desk.desk set beat = t, bye = false where one;
  end if;
  if op = 'move' then
    if body ? 'off' or body ? 'hash' and not exists (select from trading_desk.move where hash = decode(pack.body->>'hash', 'hex')) then
      truncate trading_desk.part;                          -- con un codice nuovo la copia di prima non si potrebbe più aprire
      delete from trading_desk.move where true;
    end if;
    if body ? 'hash' then
      insert into trading_desk.move (hash, expires) values (decode(body->>'hash', 'hex'), t) on conflict (one) do nothing;
    end if;
    if body ? 'days' then                                  -- vale finché il desk lo rinnova. Uno annullato non rinasce
      update trading_desk.move set expires = t + least((pack.body->>'days')::integer, 90) * interval '1 day' where one;
    end if;
    return coalesce((select json_build_object('now', trading_desk.ts(t), 'expires', trading_desk.ts(expires), 'at', trading_desk.ts(at), 'said', said,
      'list', case when trading_desk.ts(at) is distinct from (pack.body->>'at')::numeric then list end,
      'asked', case when seen > t - interval '1 minute' then asked end, 'parts', (select count(*) from trading_desk.part),
      'bytes', (select coalesce(sum(length(x.body)), 0) from trading_desk.part x), 'db', pg_catalog.pg_database_size(pg_catalog.current_database())) from trading_desk.move), 'null');
  end if;
  if not exists (select from trading_desk.move) then perform trading_desk.fail(404, 'nessun trasloco preparato'); end if;
  if op = 'have' then
    return (select coalesce(json_object_agg(encode(id, 'hex'), length(x.body)), '{}') from trading_desk.part x);
  elsif op = 'part' then
    if not trading_desk.room() then perform trading_desk.fail(507, 'sul ponte lo spazio sta finendo'); end if;
    insert into trading_desk.part select decode(key, 'hex'), decode(value, 'base64') from jsonb_each_text(body->'parts') on conflict do nothing;
  elsif op = 'drop' then                                   -- gli avanzi di copie interrotte: resta solo ciò che il desk nomina
    if jsonb_typeof(body->'keep') is distinct from 'array' then perform trading_desk.fail(400, 'cosa resta?'); end if;
    delete from trading_desk.part where id in (select x.id from trading_desk.part x where not encode(x.id, 'hex') = any (array(select jsonb_array_elements_text(pack.body->'keep'))) limit few);
    return json_build_object('left', (select count(*) from trading_desk.part x where not encode(x.id, 'hex') = any (array(select jsonb_array_elements_text(pack.body->'keep')))));
  elsif op = 'copy' then
    if exists (select from jsonb_array_elements_text(body->'ids') x where not exists (select from trading_desk.part where id = decode(x, 'hex'))) then
      perform trading_desk.fail(400, 'alla copia mancano dei pezzi');
    end if;
    update trading_desk.move set list = pack.body->>'list', at = t where one;
    delete from trading_desk.part where id in (select y.id from trading_desk.part y where y.id not in (select decode(x, 'hex') from jsonb_array_elements_text(pack.body->'ids') x) limit few);
  else                                                     -- give: da qui in poi il desk è l'altra macchina
    if coalesce(body->>'to', '') = '' then perform trading_desk.fail(400, 'a chi?'); end if;
    update trading_desk.desk set place = pack.body->>'to', beat = t - interval '10 seconds', bye = false      -- dieci secondi fa: così il primo segno di vita dell'altra si registra subito
      where place = pack.body->>'place';
  end if;
  return json_build_object('now', trading_desk.ts(t), 'at', (select trading_desk.ts(at) from trading_desk.move));
end $$;

-- Prendere il posto di un desk che tace da più di tre minuti: si riparte dalla sua ultima copia. A uno che lavora non si può togliere.
create or replace function trading_desk.take(me text) returns void
language plpgsql set search_path = '' as $$
begin
  update trading_desk.desk set place = me, beat = clock_timestamp(), bye = false
    where place is distinct from me and me is not null and (beat is null or beat < clock_timestamp() - interval '3 minutes');
  if not exists (select from trading_desk.desk where place = me) then perform trading_desk.fail(409, 'il desk è ancora in funzione'); end if;
end $$;

-- Quello che può chiedere la macchina nuova, con il gettone che si ricava dal codice.
create or replace function trading_desk.from_new(op text, body jsonb) returns json
language plpgsql set search_path = '' as $$
declare
  t  timestamptz := clock_timestamp();
  me text := body->>'place';
  d  trading_desk.desk;
begin
  if op = 'fetch' then
    return (select coalesce(json_object_agg(encode(id, 'hex'), translate(encode(x.body, 'base64'), E'\n', '')), '{}') from trading_desk.part x
            where id in (select decode(i, 'hex') from jsonb_array_elements_text(from_new.body->'ids') i));
  elsif op = 'say' then
    update trading_desk.move set said = (select jsonb_agg(v order by n) from (
      select v, n from jsonb_array_elements(said || jsonb_build_array(jsonb_build_array(trading_desk.ts(t), left(from_new.body->>'text', 300)))) with ordinality x(v, n) order by n desc limit 60) z) where one;
    return json_build_object('ok', true);
  elsif op = 'look' then
    if (body->>'ready')::boolean and me is not null then   -- la richiesta vale un minuto: il desk non si ferma per una macchina che non c'è più
      update trading_desk.move set asked = me, seen = t where asked is null or asked = me or seen < t - interval '1 minute';
    end if;
  elsif op = 'take' then
    perform trading_desk.take(me);
  else
    perform trading_desk.fail(400, 'richiesta sconosciuta');
  end if;
  select * into d from trading_desk.desk;
  return (select json_build_object('now', trading_desk.ts(t), 'beat', trading_desk.ts(d.beat), 'mine', coalesce(d.place = me, false), 'at', trading_desk.ts(at),
    'said', case when (from_new.body->>'said')::boolean then said end,
    'list', case when not coalesce((from_new.body->>'said')::boolean, false) and trading_desk.ts(at) is distinct from (from_new.body->>'at')::numeric then list end) from trading_desk.move);
end $$;

-- Quello che può chiedere il desk.
create or replace function trading_desk.from_desk(op text, body jsonb) returns json
language plpgsql set search_path = '' as $$
declare
  t   timestamptz := clock_timestamp();
  was trading_desk.desk;                                   -- com'era prima di questa chiamata: dice al desk se lo davano per disperso
  off boolean := coalesce((body->>'bye')::boolean, false); -- lo stanno spegnendo apposta: il suo silenzio non deve allarmare
  r   bigint;
begin
  if op = 'code' then
    delete from trading_desk.code where expires < t;
    insert into trading_desk.code values (decode(body->>'hash', 'hex'), t + least((body->>'ttl')::integer, 86400) * interval '1 second', body->>'box');
    return json_build_object('ok', true);
  elsif op = 'forget' then
    delete from trading_desk.phone where id::text = body->>'id';
    update trading_desk.desk set rev = rev + 1 where one;
    return json_build_object('ok', true);
  elsif op = 'phones' then
    return (select coalesce(json_agg(json_build_object('id', id, 'name', name, 'sub', sub, 'prefs', prefs, 'seen', trading_desk.ts(seen)) order by born), '[]') from trading_desk.phone);
  elsif op = 'take' then
    perform trading_desk.take(body->>'place');
    return json_build_object('ok', true);
  elsif op not in ('sync', 'move', 'have', 'part', 'drop', 'copy', 'give') then
    perform trading_desk.fail(400, 'richiesta sconosciuta');
  end if;
  update trading_desk.desk set place = from_desk.body->>'place' where place is null and from_desk.body->>'place' is not null;       -- il primo che si presenta
  if exists (select from trading_desk.desk where place is distinct from from_desk.body->>'place') then
    perform trading_desk.fail(409, 'il desk si è spostato su un''altra macchina');
  end if;
  if op <> 'sync' then return trading_desk.pack(op, body); end if;

  if body ? 'docs' then
    insert into trading_desk.doc select key, (trading_desk.ts(t) * 1000)::bigint, value from jsonb_each_text(body->'docs')
      on conflict (name) do update set v = excluded.v, body = excluded.body;
  end if;
  if body ? 'gone' then                                    -- il servizio delle notifiche dice che quell'indirizzo non esiste più
    update trading_desk.phone set sub = null where sub->>'endpoint' in (select jsonb_array_elements_text(body->'gone'));
    if found then update trading_desk.desk set rev = rev + 1 where one; end if;
  end if;
  if body ? 'taken' then
    update trading_desk.command set taken = t where taken is null and id::text in (select jsonb_array_elements_text(body->'taken'));
    delete from trading_desk.command where at < t - interval '30 days';
  end if;

  select * into was from trading_desk.desk;
  if body ? 'wills' then
    delete from trading_desk.will where true;              -- dalle API Supabase vuole sempre un «where»
    insert into trading_desk.will (phone, url, headers, body, expires)
      select p.id, w->>'url', w->'headers', decode(w->>'body', 'base64'), to_timestamp((w->>'expires')::float8)
      from jsonb_array_elements(body->'wills') w join trading_desk.phone p on p.id::text = w->>'phone'
      where trading_desk.push_host(w->>'url');
  elsif was.told is not null then
    update trading_desk.will set tries = 0, done = false where true;
  end if;
  if was.beat is null or was.beat < t - interval '10 seconds' or was.told is not null or was.bye <> off
     or was.push is distinct from coalesce(body->>'push', was.push) then
    update trading_desk.desk d set beat = t, told = null, bye = off, push = coalesce(body->>'push', d.push) where d.one;
  end if;

  select rev into r from trading_desk.desk;
  return json_build_object('now', trading_desk.ts(t), 'beat', trading_desk.ts(was.beat), 'told', trading_desk.ts(was.told), 'rev', r,
    'watch', exists (select from trading_desk.phone where seen > t - interval '15 seconds'),
    'asked', (select asked from trading_desk.move where seen > t - interval '1 minute' and asked is distinct from was.place),
    'seen', (select coalesce(json_object_agg(id, trading_desk.ts(seen)), '{}') from trading_desk.phone),
    'commands', (select coalesce(json_agg(json_build_object('id', id, 'kind', kind, 'phone', phone, 'name', name, 'at', trading_desk.ts(at)) order by id), '[]')
                 from trading_desk.command where taken is null),
    'phones', case when r is distinct from (body->>'rev')::bigint then
                (select coalesce(json_agg(json_build_object('id', id, 'name', name, 'sub', sub, 'prefs', prefs) order by born), '[]') from trading_desk.phone) end);
end $$;

-- Quello che può chiedere un dispositivo abbinato.
create or replace function trading_desk.from_phone(p trading_desk.phone, op text, body jsonb) returns json
language plpgsql set search_path = '' as $$
declare
  t timestamptz := clock_timestamp();
  d trading_desk.desk;
  h bytea[];                                               -- le impronte dei biglietti di un invito
begin
  if op = 'device' then
    if body ? 'sub' and jsonb_typeof(body->'sub') <> 'null' and not trading_desk.push_host(body->'sub'->>'endpoint') then
      perform trading_desk.fail(400, 'servizio di notifiche non ammesso');
    end if;
    update trading_desk.phone x set sub = case when body ? 'sub' then nullif(body->'sub', 'null') else x.sub end, prefs = coalesce(body->'prefs', x.prefs) where x.id = p.id;
    update trading_desk.desk set rev = rev + 1 where one;
  elsif op in ('stop', 'test') then                        -- una richiesta ancora in viaggio basta: ripeterla non aggiunge niente
    insert into trading_desk.command (kind, phone, name)
      select op, p.id, p.name where not exists (select from trading_desk.command where kind = op and taken is null and (op = 'stop' or phone = p.id));
  elsif op = 'cancel' then                                 -- si ritira solo un blocco che il desk non ha ancora ricevuto
    delete from trading_desk.command where kind = 'stop' and taken is null;
  elsif op = 'invite' then                                 -- per collegare un altro dei propri dispositivi: dura un quarto d'ora, e uno nuovo annulla quello di prima
    select array_agg(case when x ~ '^[0-9a-f]{64}$' then decode(x, 'hex') end) into h from jsonb_array_elements_text(case when jsonb_typeof(body->'hashes') = 'array' then body->'hashes' else '[]' end) x;
    if h is null or cardinality(h) > 3 or array_position(h, null) is not null or coalesce(body->>'box', '') = '' then perform trading_desk.fail(400, 'invito non valido'); end if;
    delete from trading_desk.code where expires < t or phone = p.id;
    insert into trading_desk.code select distinct x, t + interval '15 minutes', from_phone.body->>'box', p.id from unnest(h) x;
  elsif op = 'forget' then
    delete from trading_desk.phone where id::text = coalesce(body->>'id', p.id::text);
    update trading_desk.desk set rev = rev + 1 where one;
    return json_build_object('ok', true);
  elsif op not in ('view', 'pair') then
    perform trading_desk.fail(400, 'richiesta sconosciuta');
  end if;

  update trading_desk.phone x set seen = t, box = case when op = 'pair' then x.box end where x.id = p.id and (x.seen < t - interval '4 seconds' or x.box is not null and op <> 'pair');
  select * into d from trading_desk.desk;
  return json_build_object('now', trading_desk.ts(t), 'beat', trading_desk.ts(d.beat), 'bye', d.bye, 'told', trading_desk.ts(d.told), 'push', d.push,
    'me', (select json_build_object('id', id, 'name', name, 'on', sub is not null, 'prefs', prefs) from trading_desk.phone where id = p.id),
    'docs', (select coalesce(json_object_agg(name, json_build_array(v, x.body)), '{}') from trading_desk.doc x where v > coalesce((from_phone.body->'have'->>name)::bigint, 0)),
    'stop', (select json_build_object('id', id, 'name', name, 'at', trading_desk.ts(at), 'taken', trading_desk.ts(taken)) from trading_desk.command
             where kind = 'stop' and (taken is null or taken > t - interval '1 day') order by id desc limit 1),
    'phones', case when body ? 'phones' then (select json_agg(json_build_object('id', id, 'name', name, 'on', sub is not null, 'seen', trading_desk.ts(seen)) order by born) from trading_desk.phone) end);
end $$;

-- Un dispositivo nuovo: il codice del desk vale una volta sola. Il gettone lo inventa il dispositivo, qui ne arriva l'impronta.
-- Se la risposta si è persa per strada, lo stesso dispositivo può richiederla: gli altri no, il codice non c'è più.
create or replace function trading_desk.pair(h bytea, body jsonb) returns json
language plpgsql set search_path = '' as $$
declare
  p trading_desk.phone;
  b text;
  v json;
begin
  select * into p from trading_desk.phone where hash = h and box is not null;
  if found then return json_build_object('box', p.box, 'view', trading_desk.from_phone(p, 'pair', body)); end if;
  delete from trading_desk.code where hash = sha256(convert_to(body->>'code', 'UTF8')) and expires > now() returning box into b;
  if not found then perform trading_desk.fail(410, 'codice già usato o scaduto'); end if;
  if (select count(*) from trading_desk.phone) >= 10 then perform trading_desk.fail(409, 'ci sono già dieci dispositivi'); end if;
  insert into trading_desk.phone (hash, name) values (h, coalesce(nullif(left(body->>'name', 40), ''), 'Dispositivo')) returning * into p;
  update trading_desk.desk set rev = rev + 1 where one;
  v := trading_desk.from_phone(p, 'pair', body);
  update trading_desk.phone set box = b where id = p.id;
  return json_build_object('box', b, 'view', v);
end $$;

-- La porta.
create or replace function public.trading_desk(op text, token text, body jsonb default '{}') returns json
language plpgsql security definer set search_path = '' as $$
declare
  h bytea := sha256(convert_to(token, 'UTF8'));
  p trading_desk.phone;
begin
  if exists (select from trading_desk.desk where hash = h) then return trading_desk.from_desk(op, body); end if;
  if pg_column_size(body) > 16384 or length(token) < 40 then perform trading_desk.fail(400, 'richiesta non valida'); end if;
  if op = 'pair' then return trading_desk.pair(h, body); end if;
  if exists (select from trading_desk.move where hash = h and expires > now()) then return trading_desk.from_new(op, body); end if;
  select * into p from trading_desk.phone where hash = h;
  if not found then perform trading_desk.fail(401, 'gettone non valido'); end if;
  return trading_desk.from_phone(p, op, body);
end $$;
comment on function public.trading_desk is 'Unica porta del ponte fra il trading desk, il telefono e la macchina su cui si sposta. Chiunque può chiamarla, ma senza un gettone valido risponde solo con un errore';

-- Ogni minuto: se il desk tace da più di tre, partono le notifiche che lui stesso ha lasciato pronte. Una copia scaduta si butta.
create or replace function trading_desk.watch() returns integer
language plpgsql set search_path = '' as $$
declare
  w trading_desk.will;
  s integer;
  n integer := 0;
begin
  update trading_desk.desk set told = now() where told is null and not bye and beat < now() - interval '3 minutes';
  if extract(minute from now()) = 0 then
    delete from cron.job_run_details where jobid in (select jobid from cron.job where jobname = 'trading-desk') and end_time < now() - interval '1 day';
  end if;
  if exists (select from trading_desk.move where expires < now()) then
    truncate trading_desk.part;
    delete from trading_desk.move where true;
  end if;
  if not exists (select from trading_desk.desk where told is not null) then return 0; end if;
  perform extensions.http_set_curlopt('CURLOPT_TIMEOUT_MS', '8000');
  for w in select * from trading_desk.will where not done and tries < 5 and expires > now() loop
    begin
      select status into s from extensions.http(('POST', w.url, (select array_agg(extensions.http_header(key, value)) from jsonb_each_text(w.headers)),
        'application/octet-stream', extensions.bytea_to_text(w.body))::extensions.http_request);
    exception when others then s := 0;                     -- la rete può mancare: si riprova al minuto dopo
    end;
    update trading_desk.will set tries = tries + 1, done = s between 200 and 299 or s in (400, 401, 403, 404, 410) where phone = w.phone;
    if s in (404, 410) then
      update trading_desk.phone set sub = null where id = w.phone and sub->>'endpoint' = w.url;
      update trading_desk.desk set rev = rev + 1 where one;
    end if;
    n := n + (s between 200 and 299)::integer;
  end loop;
  return n;
end $$;

-- Da fuori si chiama solo la porta.
revoke all on all functions in schema trading_desk from public;
revoke all on function public.trading_desk(text, text, jsonb) from public, anon, authenticated, service_role;
grant execute on function public.trading_desk(text, text, jsonb) to anon;

select cron.schedule('trading-desk', '* * * * *', 'select trading_desk.watch()');
