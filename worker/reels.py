"""Render a portrait MP4 and speech-timed SRT from one ranked source range."""
import os
from pathlib import Path
import subprocess


def timestamp(ms):
    seconds, ms = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02},{ms:03}"


def subtitles(words, start, end):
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
    blocks = []
    for index, cue in enumerate(cues):
        stop = cue[-1][1]
        if index+1 < len(cues):
            stop = min(stop, cues[index+1][0][0])
        if stop > cue[0][0]:
            blocks.append(f"{len(blocks)+1}\n{timestamp(cue[0][0])} --> {timestamp(stop)}\n" +
                          " ".join(w[2] for w in cue))
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def render_reel(source, folder, candidate, words, credit):
    start, end = candidate["start_ms"], candidate["end_ms"]
    srt = subtitles(words, start, end)
    (folder/"captions.srt").write_text(srt, encoding="utf-8")
    vf = ("scale=1080:1920:force_original_aspect_ratio=decrease:force_divisible_by=2,"
          "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=0x101010,setsar=1,fps=30")
    if srt:
        vf += (",subtitles=captions.srt:original_size=1080x1920:force_style='"
               "FontName=DejaVu Sans,FontSize=10,Bold=1,Outline=1,Shadow=0,MarginL=12,MarginR=12,MarginV=46'")
    subprocess.run([os.getenv("FFMPEG","ffmpeg"), "-nostdin","-v","error","-y","-ss",str(start/1000),
                    "-threads","1","-i",str(Path(source).resolve()),"-t",str((end-start)/1000),
                    "-map","0:V:0","-map","0:a:0","-filter_threads","1","-vf",vf,
                    "-c:v","libx264","-threads","2","-preset","veryfast","-crf","23","-maxrate","3600k",
                    "-bufsize","7200k","-pix_fmt","yuv420p","-c:a","aac","-b:a","128k",
                    "-movflags","+faststart","-metadata","comment="+credit,"reel.mp4"],
                   cwd=folder,check=True,timeout=600)
    return bool(srt)
