"""Render the saved edit decision list against original source timestamps."""
import os
from pathlib import Path
import subprocess
import numpy as np
from reels import caption_groups, render_reel, srt_from_groups


def waveform(source):
    # Stream the PCM in bounded blocks. One displayed peak represents 250 ms.
    command=[os.getenv("FFMPEG","ffmpeg"),"-nostdin","-v","error","-i",str(source),"-map","0:a:0",
             "-vn","-ac","1","-ar","4000","-f","s16le","pipe:1"]
    values=[]
    with subprocess.Popen(command,stdout=subprocess.PIPE) as process:
        while block:=process.stdout.read(2000):
            samples=np.frombuffer(block,dtype="<i2").astype(np.float32)
            values.append(round(float(np.abs(samples).max())/32768,3))
        if process.wait():
            raise ValueError("Could not measure source audio.")
    return values


def render_edit(source,folder,doc,original_words,credit,game,dimensions,report=None, *, source_has_audio=True, stage=None):
    words=list(original_words)
    for index,start,end,text in doc["changes"]:
        words[index]=[start,end,text]
    words=sorted((w for w in words if w[2].strip()),key=lambda w:(w[0],w[1]))
    offset=0
    edited_groups=[]
    paths=[]
    for number,(start,end) in enumerate(doc["sections"]):
        part=folder/str(number)
        part.mkdir()
        settings={**doc,"game_offset_ms":offset}
        render_reel(source,part,dict(start_ms=start,end_ms=end,render_settings=settings),words,credit,game,dimensions,
                    (lambda ms: report(offset+ms)) if report else None, source_has_audio=source_has_audio, stage=stage if number == 0 else None)
        paths.append(part/"reel.mp4")
        for group in caption_groups(words,start,end):
            edited_groups.append([(offset+a,offset+b,text) for a,b,text in group])
        offset+=end-start
    srt=srt_from_groups(edited_groups)
    (folder/"captions.srt").write_text(srt,encoding="utf-8")
    if len(paths)==1:
        paths[0].rename(folder/"reel.mp4")
    else:
        (folder/"parts.txt").write_text("".join(f"file '{i}/reel.mp4'\nduration {(b-a)/1000:.3f}\n" for i,(a,b) in enumerate(doc["sections"])))
        subprocess.run([os.getenv("FFMPEG","ffmpeg"),"-nostdin","-v","error","-y","-f","concat","-safe","1",
                        "-i","parts.txt","-t",str(offset/1000),"-c","copy","-metadata","comment="+credit,
                        "-movflags","+faststart","reel.mp4"],cwd=folder,check=True,timeout=180)
    return bool(srt)
