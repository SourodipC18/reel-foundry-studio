"use client";
import {useEffect,useState} from "react";
import type {SupabaseClient} from "@supabase/supabase-js";

type Clip={id:string;url:string;seconds:number;title:string;reason:string;score:number|null;editor:string|null};
export default function ManagedResults({db,job,count}:{db:SupabaseClient;job:string;count:number}) {
  const [clips,setClips]=useState<Clip[]>([]);
  const [message,setMessage]=useState("Finding highlights with Vizard…");
  useEffect(()=>{
    let active=true;
    let timer:ReturnType<typeof setTimeout>;
    const abort=new AbortController();
    async function poll() {
      let delay=30000;
      try {
        const {data}=await db.auth.getSession();
        if (!data.session || !active) return;
        const response=await fetch("/api/managed-clips?job="+job,{headers:{Authorization:"Bearer "+data.session.access_token},signal:abort.signal,cache:"no-store"});
        const result=await response.json();
        if (!active) return;
        if (response.ok && Array.isArray(result.clips)) {
          setClips(result.clips);
          setMessage(result.clips.length ? "" : "The provider returned no qualifying 15–60 second highlights.");
          delay=6*24*60*60*1000;
        } else if (!response.ok) {
          setMessage(result.message || "Could not open this batch.");
          if (response.status < 500) return;
        }
      } catch {
        if (active) setMessage("Could not check the batch. Retrying shortly.");
      }
      if (active) timer=setTimeout(()=>void poll(),delay);
    }
    void poll();
    return ()=>{active=false;abort.abort();clearTimeout(timer);};
  },[db,job]);
  return <section aria-label="Managed highlights"><p role="status">{message || `${Math.min(clips.length,count)} of ${count} requested Reels available.`}</p>
    {clips.slice(0,count).map(clip=><div key={clip.id}><h4>{clip.title}</h4>
      <p>{Math.round(clip.seconds)} sec{clip.score!==null && ` · Editorial score ${clip.score}/10 (Vizard)`}</p>
      {clip.reason && <p>{clip.reason}</p>}
      <video controls playsInline preload="none" src={clip.url}/>
      <div className="actions"><a href={clip.url} target="_blank" rel="noreferrer">Open MP4</a>
      {clip.editor && <a href={clip.editor} target="_blank" rel="noreferrer">Edit in Vizard</a>}</div>
    </div>)}</section>;
}
