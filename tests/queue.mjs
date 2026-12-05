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
create table storage.objects(bucket_id text,name text,metadata jsonb); alter table storage.objects enable row level security;
grant usage on schema storage to authenticated; grant select,insert on storage.objects to authenticated;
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
await db.exec(
  await readFile(
    new URL(
      "../supabase/migrations/20261129000300_source_analysis.sql",
      import.meta.url,
    ),
    "utf8",
  ),
);
await db.exec(await readFile(new URL("../supabase/migrations/20261130000100_reels.sql",import.meta.url),"utf8"));
await db.exec(await readFile(new URL("../supabase/migrations/20261130000200_export_presets.sql",import.meta.url),"utf8"));
await db.exec(await readFile(new URL("../supabase/migrations/20261130000300_reel_editor.sql",import.meta.url),"utf8"));
await db.exec(await readFile(new URL("../supabase/migrations/20261130000400_reel_progress.sql",import.meta.url),"utf8"));
await db.exec(await readFile(new URL("../supabase/migrations/20261130000500_batch_reliability.sql",import.meta.url),"utf8"));
await db.exec(await readFile(new URL("../supabase/migrations/20261130000600_managed_fallback.sql",import.meta.url),"utf8"));
await db.exec(await readFile(new URL("../supabase/migrations/20261201000100_source_uploads.sql",import.meta.url),"utf8"));
await db.exec(await readFile(new URL("../supabase/migrations/20261201000200_project_cleanup.sql",import.meta.url),"utf8"));
await db.exec(await readFile(new URL("../supabase/migrations/20261205000100_source_attachment.sql",import.meta.url),"utf8"));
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
await db.exec("reset role");
await query(
  "update render_jobs set source=jsonb_build_object('sha256','reference') where id=$1",
  [id],
);
await login(alice);
await query("select queue_analysis($1)", [id]);
await query("select queue_analysis($1)", [id]);
assert.equal((await query("select job_id from source_analyses")).length, 1);
await assert.rejects(
  () => query("select transcript from source_analyses"),
  /permission denied/,
);
await login(bob);
assert.equal((await query("select job_id from source_analyses")).length, 0);
await assert.rejects(
  () => query("select queue_analysis($1)", [id]),
  /invitation/,
);
await db.exec("reset role; set role service_role");
const firstAnalysis = (await query("select * from claim_analysis()"))[0];
assert.equal(firstAnalysis.job_id, id);
assert.equal(firstAnalysis.source.sha256, "reference");
assert.equal((await query("select * from claim_analysis()")).length, 0);
await query(
  "update source_analyses set lease_until=now()-interval '1 min',checkpoint=jsonb_build_object('version',1) where job_id=$1",
  [id],
);
const resumedAnalysis = (await query("select * from claim_analysis()"))[0];
assert.notEqual(resumedAnalysis.lease, firstAnalysis.lease);
assert.equal(resumedAnalysis.checkpoint.version, 1);
await query(
  "update source_analyses set status='ready',checkpoint=null where job_id=$1",
  [id],
);
await login(alice);
await query("select queue_analysis($1)", [id]);
assert.equal(
  (await query("select status from source_analyses"))[0].status,
  "ready",
);
await assert.rejects(() => query("select generate_reels($1,11)", ["J7DzL2_Na80"]), /5 to 10/);
await db.exec("reset role");
await query("update source_analyses set candidates=$2,transcript=$3 where job_id=$1", [id, JSON.stringify(Array.from({length:10},(_,i)=>({title:String(i)}))), '{"words":[]}']);
await login(alice);
await query("select generate_reels($1,5)",["J7DzL2_Na80"]);
await query("select generate_reels($1,5)",["J7DzL2_Na80"]);
assert.equal((await query("select reel_id from reels")).length,5);
await db.exec("reset role; set role service_role");
const claimedReel=(await query("select * from claim_reel()"))[0];
assert.equal(claimedReel.candidate.title,"0");
await query("update reels set status='ready',export_key='alice/1.mp4',subtitle_key='alice/1.srt' where reel_id=$1",[claimedReel.reel_id]);
await db.exec("reset role; insert into storage.objects values ('foundry-media','alice/1.mp4'),('foundry-media','alice/1.srt')");
await login(alice);
await query("select generate_reels($1,10)",["J7DzL2_Na80"]);
assert.equal((await query("select reel_id from reels")).length,10);
assert.equal((await query("select name from storage.objects where name like 'alice/1.%'")).length,2);
await login(bob);
assert.equal((await query("select reel_id from reels")).length,0);
assert.equal((await query("select name from storage.objects")).length,0);
await login(alice);
await assert.rejects(()=>query("select generate_styled_reels($1,5,'bold','fit',$2)",["J7DzL2_Na80",bob]),/unavailable/);
await query("select generate_styled_reels($1,5,'bold','auto',null)",["J7DzL2_Na80"]);
assert.equal((await query("select candidate->'render_settings'->>'style' as style,status from reels where position=1"))[0].style,"bold");
await db.exec("reset role");
await query("update reels set status='ready' where position=1");
await login(alice);
await query("select generate_styled_reels($1,5,'bold','auto',null)",["J7DzL2_Na80"]);
assert.equal((await query("select status from reels where position=1"))[0].status,"ready");
await db.exec("reset role");
await query("update source_analyses set duration_ms=90000,coverage=$2,transcript=$3 where job_id=$1",[id,'{"word_count":1}','{"words":[[0,900,"hello"]]}']);
const rid=claimedReel.reel_id;
await login(alice);
const context=(await query("select editor_context($1) as value",[rid]))[0].value;
assert.equal(context.words[0][2],"hello");
const draft={sections:[[0,2200],[4000,5100]],changes:[[0,0,700,"hi"]],style:"bold",frame:"crop",crop:.4,caption_y:80,volume:1,game_volume:0,game:null};
await query("select save_reel_draft($1,0,$2)",[rid,draft]);
await assert.rejects(()=>query("select save_reel_draft($1,0,$2)",[rid,draft]),/another tab/);
await query("select queue_edit($1,1)",[rid]);await query("select queue_edit($1,1)",[rid]);
assert.equal((await query("select revision from edit_renders")).length,2);
await login(bob);
await assert.rejects(()=>query("select editor_context($1)",[rid]),/access/);
assert.equal((await query("select revision from edit_renders")).length,0);
await db.exec("reset role;set role service_role");
assert.equal((await query("select * from claim_edit()")).length,1);
// Interrupt a partly completed batch, resume it twice, then lose a worker lease.
const interrupted = (await query("select * from claim_reel()"))[0];
await login(bob);
await assert.rejects(() => query("select control_batch($1,false)", [id]), /Owner access/);
await login(alice);
await query("select control_batch($1,false)", [id]);
assert.equal((await query("select status from reels where reel_id=$1",[rid]))[0].status,"ready");
assert.equal((await query("select status from reels where reel_id=$1",[interrupted.reel_id]))[0].status,"cancelled");
await db.exec("reset role; set role service_role");
assert.equal((await query("select * from claim_reel()")).length,0);
assert.equal((await query("update reels set status='ready' where reel_id=$1 and lease=$2 returning reel_id",[interrupted.reel_id,interrupted.lease])).length,0);
await login(alice);
await query("select control_batch($1,true)", [id]);
await query("select control_batch($1,true)", [id]);
await db.exec("reset role; set role service_role");
const resumed=(await query("select * from claim_reel()"))[0];
await query("update reels set lease_until=now()-interval '1 second' where reel_id=$1",[resumed.reel_id]);
const recovered=(await query("select * from claim_reel()"))[0];
assert.equal(recovered.reel_id,resumed.reel_id);
assert.notEqual(recovered.lease,resumed.lease);
assert.equal((await query("update reels set status='failed' where lease=$1 returning reel_id",[resumed.lease])).length,0);
await query("update reels set status='ready',lease=null where lease=$1",[recovered.lease]);
await db.exec("reset role");
await query("update worker_usage set starts=100");
assert.equal((await query("select * from claim_reel()")).length,0);
await query("update worker_usage set day=day-1");
assert.equal((await query("select * from claim_reel()")).length,1);
await query("insert into storage.objects values('foundry-media','near-cap',$1)",[JSON.stringify({size:943718390})]);
await query("select reserve_outputs($1)",[JSON.stringify({a:5,b:5})]);
await query("select reserve_outputs($1)",[JSON.stringify({a:5,b:5})]);
await assert.rejects(()=>query("select reserve_outputs($1)",[JSON.stringify({x:1})]),/storage limit/);
await login(alice);
assert.equal((await query("select studio_usage() value"))[0].value.reserved_bytes,943718400);
await assert.rejects(()=>query("select reserve_gameplay($1)",[alice+"/"+bob+".mp4"]),/storage limit/);
await assert.rejects(()=>query("select reserve_outputs('{}')"),/permission denied/);
await db.exec("reset role");
await query("update render_jobs set status='ready' where id=$1",[second.id]);
await login(alice);
const [paid] = await query("select generate_with_fallback($1,5,'clean','auto',null,true) id",["PAID0000001"]);
await db.exec("reset role; set role service_role");
const paidJob=await claim();
assert.equal(paidJob.id,paid.id);
const reserve=(lease,minutes,limit)=>query("select reserve_managed_batch($1,$2,$3,$4) yes",[paid.id,lease,minutes,limit]);
assert.equal((await reserve(alice,5,10))[0].yes,false);
assert.equal((await reserve(paidJob.lease,11,10))[0].yes,false);
assert.equal((await reserve(paidJob.lease,5,10))[0].yes,true);
assert.equal((await reserve(paidJob.lease,5,10))[0].yes,false);
await login(bob);
assert.equal((await query("select job_id from managed_batches")).length,0);
await login(alice);
assert.equal((await query("select job_id from managed_batches")).length,1);
await assert.rejects(()=>reserve(paidJob.lease,1,10),/permission denied/);
await db.exec("reset role");
await query("delete from storage.objects where name='near-cap'");
await query("update render_jobs set status='failed' where id=$1",[paid.id]);
const uploadId="00000000-0000-0000-0000-000000000033";
const uploadKey=alice+"/"+uploadId+"/upload/source-0000";
await login(alice);
await query("select begin_source_upload($1,'Lesson.mp4',100,5)",[uploadId]);
await assert.rejects(()=>query("select finish_source_upload($1,'clean','auto',null)",[uploadId]),/incomplete/);
await assert.rejects(()=>query("insert into storage.objects values ('foundry-media',$1,$2)",[uploadKey+"x",{size:100}]),/row-level security/);
await login(bob);
await assert.rejects(()=>query("insert into storage.objects values ('foundry-media',$1,$2)",[uploadKey,{size:100}]),/row-level security/);
await login(alice);
await query("insert into storage.objects values ('foundry-media',$1,$2)",[uploadKey,{size:100}]);
assert.equal((await query("select name from storage.objects where name=$1",[uploadKey])).length,0);
await query("select finish_source_upload($1,'bold','fit',null)",[uploadId]);
await query("select finish_source_upload($1,'clean','auto',null)",[uploadId]);
await query("select control_batch($1,false)",[uploadId]);
await query("select control_batch($1,true)",[uploadId]);
assert.equal((await query("select status from render_jobs where id=$1",[uploadId]))[0].status,"queued");
await db.exec("reset role");
assert.equal((await query("select video_id,export_settings from render_jobs where id=$1",[uploadId]))[0].export_settings.style,"bold");
await login(bob);
await assert.rejects(()=>query("select remove_project($1)",[uploadId]),/Owner access/);
await login(alice);
await assert.rejects(()=>query("select remove_project($1)",[uploadId]),/active work/);
await query("select control_batch($1,false)",[uploadId]);
await query("select remove_project($1)",[uploadId]);
assert.equal((await query("select id from render_jobs where id=$1",[uploadId])).length,0);
await db.exec("reset role");
await query("update project_cleanup set process_after=now() where project_id=$1",[uploadId]);
await db.exec("set role service_role");
assert.deepEqual((await query("select * from next_project_cleanup()"))[0].parts,[uploadKey]);
await query("select complete_project_cleanup($1)",[uploadId]);
assert.equal((await query("select * from next_project_cleanup()")).length,1);
await db.exec("reset role");
await query("delete from storage.objects where name=$1",[uploadKey]);
await query("select complete_project_cleanup($1)",[uploadId]);
assert.equal((await query("select * from next_project_cleanup()")).length,0);
await login(alice);
const linkJob = await enqueue("attachment1");
await db.exec("reset role");
await query("update render_jobs set status='unavailable',reel_count=6 where id=$1",[linkJob]);
await login(bob);
await assert.rejects(()=>query("select begin_source_attachment($1,80)",[linkJob]));
await login(alice);
const [{attempt}] = await query("select begin_source_attachment($1,80) attempt",[linkJob]);
await assert.rejects(()=>query("select finish_source_attachment($1,$2)",[linkJob,attempt]),/incomplete/);
const attachKey = alice+"/"+linkJob+"/attachments/"+attempt+"/source-0000";
await query("insert into storage.objects values ('foundry-media',$1,$2)",[attachKey,{size:80}]);
await query("select finish_source_attachment($1,$2)",[linkJob,attempt]);
await query("select finish_source_attachment($1,$2)",[linkJob,attempt]);
await db.exec("reset role");
const [attached] = await query("select status,video_id,reel_count,source from render_jobs where id=$1",[linkJob]);
assert.equal(attached.status,"queued");
assert.equal(attached.video_id,"attachment1");
assert.equal(attached.reel_count,6);
assert.equal(attached.source.attachment_bytes,80);
assert.equal((await query("select * from project_cleanup where project_id=$1",[attempt])).length,0);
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
