"""Render a portrait MP4 and speech-timed SRT from one ranked source range."""
import os
from pathlib import Path
import subprocess


def timestamp(ms):
    seconds, ms = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02},{ms:03}"


def caption_groups(words, start, end):
    cues, group = [], []
    for begin, finish, text in words:
        begin, finish = max(begin, start) - start, min(finish, end) - start
        # SRT and libass both treat markup specially.
        text = " ".join(text.translate(str.maketrans({"<":"‹", ">":"›", "{":"(", "}":")", "\\":"／"})).split())
        if finish <= begin or not text:
            continue
        if group and (begin-group[-1][1] > 400 or finish-group[0][0] > 2150 or
                      sum(len(w[2])+1 for w in group)+len(text) > 30):
            cues.append(group)
            group = []
        group.append((begin,finish,text))
        if text.endswith((".", "?", "!")):
            cues.append(group)
            group = []
    if group:
        cues.append(group)
    return cues


def subtitles(words, start, end):
    cues = caption_groups(words, start, end)
    blocks = []
    for index, cue in enumerate(cues):
        stop = cue[-1][1]
        if index+1 < len(cues):
            stop = min(stop, cues[index+1][0][0])
        if stop > cue[0][0]:
            blocks.append(f"{len(blocks)+1}\n{timestamp(cue[0][0])} --> {timestamp(stop)}\n" +
                          " ".join(w[2] for w in cue))
    return "\n\n".join(blocks) + ("\n" if blocks else "")


ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Bold,DejaVu Sans,64,&H00FFFFFF,&H00FFFFFF,&H00111111,&H78000000,-1,0,0,0,100,100,0,0,1,5,1,2,84,84,310,1
[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""


def ass_time(ms):
    return timestamp(ms).replace(",",".")[:-1]


def bold_captions(words,start,end):
    lines = []
    for cue in caption_groups(words,start,end):
        # Split on real word edges, including gaps. Only the spoken word lights up.
        edges = sorted({point for begin,finish,_ in cue for point in (begin,finish)})
        for begin,finish in zip(edges,edges[1:]):
            if ass_time(begin)==ass_time(finish):
                continue
            tokens = [r"{\1c&H5EEFFF&}"+text+r"{\1c&HFFFFFF&}" if a<=begin<b else text
                      for a,b,text in cue]
            lines.append(f"Dialogue: 0,{ass_time(begin)},{ass_time(finish)},Bold,,0,0,0,,{' '.join(tokens)}")
    return ASS_HEADER+"\n".join(lines)+"\n"


def render_reel(source, folder, candidate, words, credit, game=None, dimensions=None):
    from framing import portrait_view

    start, end = candidate["start_ms"], candidate["end_ms"]
    settings = candidate.get("render_settings",{})
    srt = subtitles(words, start, end)
    (folder/"captions.srt").write_text(srt, encoding="utf-8")
    overlay = ""
    if srt:
        if settings.get("style")=="bold":
            (folder/"captions.ass").write_text(bold_captions(words,start,end),encoding="utf-8")
            overlay = ",ass=captions.ass"
        else:
            overlay = (",subtitles=captions.srt:original_size=1080x1920:force_style='"
                       "FontName=DejaVu Sans,FontSize=10,Bold=1,Outline=1,Shadow=0,MarginL=12,MarginR=12,MarginV=46'")
    height = 960 if game else 1920
    vf = portrait_view(source,start,end,dimensions or (16,9),height,settings.get("frame","fit"))
    command = [os.getenv("FFMPEG","ffmpeg"), "-nostdin","-v","error","-y","-ss",str(start/1000),
               "-threads","1","-i",str(Path(source).resolve())]
    if game:
        if settings.get("loop"):
            command += ["-stream_loop","-1"]
        command += ["-protocol_whitelist","file,pipe","-format_whitelist","mov,matroska,webm","-threads","1","-i",str(game)]
        bottom = "scale=1080:960:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=1080:960:(ow-iw)/2:(oh-ih)/2,setsar=1"
        command += ["-filter_complex_threads","1","-filter_complex",
                    f"[0:V:0]{vf},fps=30[top];[1:V:0]{bottom},fps=30[bottom];[top][bottom]vstack=inputs=2{overlay}[out]",
                    "-map","[out]"]
    else:
        command += ["-map","0:V:0","-filter_threads","1","-vf",vf+",fps=30"+overlay]
    command += ["-t",str((end-start)/1000),"-map","0:a:0","-c:v","libx264","-threads","2","-preset","veryfast","-crf","23",
                "-maxrate","3600k","-bufsize","7200k","-pix_fmt","yuv420p","-c:a","aac","-b:a","128k",
                "-movflags","+faststart","-metadata","comment="+credit,"reel.mp4"]
    subprocess.run(command,cwd=folder,check=True,timeout=600)
    return bool(srt)
