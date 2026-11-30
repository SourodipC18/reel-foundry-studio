import { createClient } from "@supabase/supabase-js";

function reply(body: object, status = 200) {
  return Response.json(body, { status, headers: { "Cache-Control": "private, no-store" } });
}

function providerUrl(value: unknown) {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value);
    if (url.protocol === "https:" && !url.username && !url.password && !url.port &&
      (url.hostname === "vizard.ai" || url.hostname.endsWith(".vizard.ai"))) return url.href;
  } catch {}
  return null;
}

type Video = {videoId?: string|number; videoUrl?: string; title?: string; viralScore?: string; viralReason?: string; clipEditorUrl?: string; videoMsDuration?: number};

export async function GET(request: Request) {
  const authorization = request.headers.get("authorization");
  if (!authorization?.startsWith("Bearer ")) return reply({}, 401);
  const job = new URL(request.url).searchParams.get("job");
  if (!job || !/^[a-f0-9-]{36}$/i.test(job)) return reply({}, 400);
  const key = process.env.VIZARD_API_KEY;
  if (!key) return reply({message:"Managed clipping is disabled."}, 503);
  const db = createClient(process.env.SUPABASE_URL || process.env.NEXT_PUBLIC_SUPABASE_URL!,
    process.env.SUPABASE_PUBLISHABLE_KEY || process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY ||
      process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY || process.env.SUPABASE_ANON_KEY!,
    {global:{headers:{Authorization:authorization}},auth:{persistSession:false,autoRefreshToken:false}});
  // RLS resolves only the signed-in member's project. The caller cannot supply a provider project ID.
  const {data,error} = await db.from("managed_batches").select("project_id").eq("job_id",job).maybeSingle();
  if (error || !data?.project_id) return reply({}, 404);
  try {
    const response = await fetch("https://elb-api.vizard.ai/hvizard-server-front/open-api/v1/project/query/"+data.project_id,
      {headers:{"VIZARDAI_API_KEY":key}, redirect:"error", cache:"no-store", signal:AbortSignal.timeout(15000)});
    if (!response.ok) return reply({message:"Could not check the provider. Retrying shortly."},503);
    const result = await response.json();
    if (result.code === 1000 || result.code === 4003) return reply({pending:true});
    if (result.code !== 2000) return reply({message:"Vizard could not finish this video. Check your provider workspace."},422);
    const seen = new Set<string>();
    const clips = (Array.isArray(result.videos) ? result.videos as Video[] : []).flatMap(video => {
      const url = providerUrl(video?.videoUrl);
      const id = String(video?.videoId ?? "");
      const seconds = Number(video?.videoMsDuration)/1000;
      if (!id || seen.has(id) || !url || !(seconds >= 15 && seconds <= 60.2)) return [];
      seen.add(id);
      const rating = Number.parseFloat(String(video.viralScore));
      return [{id,url,seconds,title:String(video.title || "Highlight"),reason:String(video.viralReason || ""),
        score:Number.isFinite(rating) ? Math.max(0,Math.min(10,rating)) : null,editor:providerUrl(video.clipEditorUrl)}];
    }).sort((a,b)=>(b.score ?? -1)-(a.score ?? -1));
    return reply({clips});
  } catch {
    return reply({message:"Could not reach the provider. Retrying shortly."},503);
  }
}
