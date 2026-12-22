"""Un PostgreSQL temporaneo con i ruoli e i permessi di Supabase, per provare cloud/ponte.sql senza toccare niente di vero.

Le due estensioni che in cloud ci sono già (http e pg_cron) qui sono controfigure: le notifiche non partono, si contano.
"""
from __future__ import annotations

import asyncio
import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from aiohttp import web

SQL = Path(__file__).resolve().parents[1] / "cloud/ponte.sql"
BIN = next(iter(sorted(glob.glob("/usr/lib/postgresql/*/bin/initdb"), reverse=True)), None) or shutil.which("initdb")
ROLES = """
create role postgres login createdb createrole bypassrls;
alter database postgres owner to postgres;
create role anon login; create role authenticated; create role service_role bypassrls;
create schema extensions authorization postgres; create schema cron authorization postgres;
grant usage on schema extensions to anon, authenticated; grant usage, create on schema public to postgres; grant usage on schema public to anon, authenticated;
alter default privileges for role postgres in schema public grant execute on functions to anon, authenticated, service_role;
"""
STAND_INS = """
set role postgres;
create type extensions.http_header as (field varchar, value varchar);
create type extensions.http_request as (method text, uri varchar, headers extensions.http_header[], content_type varchar, content bytea);
create type extensions.http_response as (status integer, content_type varchar, headers extensions.http_header[], content varchar);
create table extensions.sent (id bigint generated always as identity, uri text, headers jsonb, content bytea);
create table extensions.answer (status integer); insert into extensions.answer values (201);
create function extensions.http_header(varchar, varchar) returns extensions.http_header language sql as $$ select $1, $2 $$;
create function extensions.bytea_to_text(bytea) returns bytea language sql as $$ select $1 $$;
create function extensions.http_set_curlopt(varchar, varchar) returns boolean language sql as $$ select true $$;
create function extensions.http(r extensions.http_request) returns extensions.http_response language sql as $$
  insert into extensions.sent (uri, headers, content) select r.uri, (select jsonb_object_agg(field, value) from unnest(r.headers)), r.content;
  select (select status from extensions.answer), null::varchar, null::extensions.http_header[], null::varchar $$;
create table cron.job (jobid bigint generated always as identity, jobname text unique, schedule text, command text);
create table cron.job_run_details (jobid bigint, end_time timestamptz);
create function cron.schedule(text, text, text) returns bigint language sql as $$
  insert into cron.job (jobname, schedule, command) values ($1, $2, $3) on conflict (jobname) do update set command = excluded.command returning jobid $$;
"""


class Refused(Exception):
    def __init__(self, status: int, why: str) -> None:
        super().__init__(f"{status}: {why}")
        self.status, self.why = status, why


class Cloud:
    def __init__(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="ponte-"))
        self.pre = []
        if os.geteuid() == 0:                                # PostgreSQL non parte da amministratore
            shutil.chown(self.dir, "nobody")
            self.pre = ["runuser", "-u", "nobody", "--"]
        self.bin = Path(BIN).parent
        self.run("initdb", "-D", self.dir / "d", "-U", "supabase_admin", "-A", "trust", "-E", "UTF8", "--locale=C", "--no-sync")
        self.run("pg_ctl", "-D", self.dir / "d", "-l", self.dir / "log", "-w", "-o", f"-c listen_addresses= -c unix_socket_directories={self.dir} -c fsync=off -c max_connections=20", "start")
        self.sql(ROLES, "supabase_admin")
        self.sql(STAND_INS, "supabase_admin")
        self.apply()

    def run(self, prog: str, *a) -> None:
        subprocess.run([*self.pre, str(self.bin / prog), *map(str, a)], check=True, capture_output=True, cwd="/")

    def apply(self) -> None:
        self.sql(re.sub(r"(?m)^create extension.*$", "", SQL.read_text()))

    def sql(self, text: str, who: str = "postgres") -> str:
        r = subprocess.run([str(self.bin / "psql"), "-h", str(self.dir), "-U", who, "-d", "postgres", "-XAtq", "-v", "ON_ERROR_STOP=1", "-v", "VERBOSITY=verbose"],
                           input=text, capture_output=True, text=True, cwd="/")
        if r.returncode:
            m = re.search(r"ERROR:\s+(\w{5}): (.*)", r.stderr)
            if m and m[1].startswith("PT"):                  # come fa l'API di Supabase: PT401 diventa una risposta 401
                raise Refused(int(m[1][2:]), m[2])
            raise RuntimeError(r.stderr[-1500:])
        return r.stdout.strip()

    def rpc(self, op: str, token: str, body: dict | None = None):
        """La stessa chiamata che fanno l'app e il desk, con i permessi di uno sconosciuto."""
        q = [x.replace("$ponte$", "") for x in (op, token, json.dumps(body or {}))]
        return json.loads(self.sql("select public.trading_desk({}, {}, {}::jsonb)".format(*(f"$ponte${x}$ponte$" for x in q)), "anon"))

    def web(self) -> web.Application:
        """L'API di Supabase, per quel poco che serve: una sola funzione, chiamata da qualunque pagina."""
        head = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "apikey, content-type", "Access-Control-Allow-Methods": "POST"}

        async def rpc(req):
            if req.method == "OPTIONS":
                return web.Response(headers=head)
            if req.headers.get("apikey") != "sb_publishable_prova":
                return web.json_response({"message": "Invalid API key"}, status=401, headers=head)
            q = await req.json()
            try:
                return web.json_response(await asyncio.to_thread(self.rpc, q["op"], q["token"], q.get("body")), headers=head)
            except Refused as e:
                return web.json_response({"code": f"PT{e.status}", "message": e.why}, status=e.status, headers=head)
        a = web.Application(client_max_size=8_000_000)
        a.router.add_route("*", "/rest/v1/rpc/trading_desk", rpc)
        return a

    def close(self) -> None:
        try:
            self.run("pg_ctl", "-D", self.dir / "d", "-m", "immediate", "stop")
        finally:
            shutil.rmtree(self.dir, ignore_errors=True)
