import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { PGlite } from "@electric-sql/pglite";
const db = new PGlite();
await db.exec(`
create role anon; create role authenticated; create role service_role bypassrls;
create schema auth; create table auth.users(id uuid primary key);
create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('test.uid',true),'')::uuid$$;
grant usage on schema auth to authenticated, anon, service_role;
create schema storage; create table storage.buckets(id text primary key,name text,public boolean,file_size_limit bigint);
create table storage.objects(bucket_id text,name text); alter table storage.objects enable row level security;
grant usage on schema storage to authenticated; grant select on storage.objects to authenticated;
`);
await db.exec(
  await readFile(
    new URL(
      "../supabase/migrations/20261129000100_foundry.sql",
      import.meta.url,
    ),
    "utf8",
  ),
);
await db.exec(
  await readFile(
    new URL(
      "../supabase/migrations/20261129000200_workspace_access.sql",
      import.meta.url,
    ),
    "utf8",
  ),
);
const alice = "00000000-0000-0000-0000-000000000001",
  bob = "00000000-0000-0000-0000-000000000002";
const query = async (sql, args = []) => (await db.query(sql, args)).rows;
await query("insert into auth.users values ($1),($2)", [alice, bob]);
await query("insert into studio_members values ($1)", [alice]);
const login = async (id) => {
  await db.exec("reset role; set role authenticated");
  await query("select set_config('test.uid',$1,false)", [id]);
};
const enqueue = async (key) =>
  (await query("select queue_source($1) id", [key]))[0].id;
const claim = async () => (await query("select * from claim_render()"))[0];
await login(alice);
assert.equal(
  (await query("select has_studio_access() allowed"))[0].allowed,
  true,
);
const id = await enqueue("J7DzL2_Na80");
assert.equal(await enqueue("J7DzL2_Na80"), id);
await enqueue("QQV-0OUGxGs");
await assert.rejects(() => enqueue("AAAAAAAAAAA"), /Two jobs/);
await assert.rejects(
  () => query("select * from claim_render()"),
  /permission denied/,
);
await login(bob);
assert.equal(
  (await query("select has_studio_access() allowed"))[0].allowed,
  false,
);
await assert.rejects(() => enqueue("QQV-0OUGxGs"), /invitation/);
assert.equal((await query("select id from render_jobs")).length, 0);
await db.exec("reset role; set role service_role");
const first = await claim();
assert.equal(first.id, id);
const second = await claim();
assert.notEqual(second.id, id);
assert.equal(await claim(), undefined);
await query(
  "update render_jobs set lease_until=now()-interval '1 minute' where id=$1",
  [id],
);
const retry = await claim();
assert.equal(retry.id, id);
assert.notEqual(retry.lease, first.lease);
assert.equal(retry.attempts, 2);
assert.equal(
  (
    await query(
      "update render_jobs set status='ready' where id=$1 and lease=$2 returning id",
      [id, first.lease],
    )
  ).length,
  0,
);
await query(
  "update render_jobs set status='ready', export_key='alice/render.mp4', lease=null where id=$1 and lease=$2",
  [id, retry.lease],
);
await db.exec(
  "reset role; insert into storage.objects values ('foundry-media','alice/render.mp4'),('foundry-media','alice/source-0000')",
);
await login(alice);
assert.deepEqual(
  (await query("select name from storage.objects")).map((row) => row.name),
  ["alice/render.mp4"],
);
await login(bob);
assert.equal((await query("select name from storage.objects")).length, 0);
await db.exec("reset role; delete from studio_members");
await login(alice);
assert.equal((await query("select id from render_jobs")).length, 0);
assert.equal((await query("select name from storage.objects")).length, 0);
await db.exec("reset role; set role anon");
await assert.rejects(
  () => query("select has_studio_access()"),
  /permission denied/,
);
await assert.rejects(() => enqueue("AAAAAAAAAAA"), /permission denied/);
await db.close();
console.log(
  "SQL migration, invitation, idempotency, active cap, claims, expiry, fencing, workspace and storage policies passed.",
);
