"""Render a portrait MP4 and speech-timed SRT from one ranked source range."""
import os
import re
from pathlib import Path
import subprocess
import time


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
    return srt_from_groups(caption_groups(words, start, end))


def srt_from_groups(cues):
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
Style: Bold,DejaVu Sans,82,&H00FFFFFF,&H00FFFFFF,&H00111111,&H78000000,-1,0,0,0,100,100,0,0,1,6,2,2,86,86,310,1
[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""


def ass_time(ms):
    return timestamp(ms).replace(",",".")[:-1]


def caption_script(words, start, end, caption_y=None, *, bold=False):
    lines = []
    cues = caption_groups(words, start, end)
    for index, cue in enumerate(cues):
        stop = min(cue[-1][1], cues[index+1][0][0]) if index+1 < len(cues) else cue[-1][1]
        if not bold:
            if ass_time(cue[0][0]) != ass_time(stop):
                lines.append(f"Dialogue: 0,{ass_time(cue[0][0])},{ass_time(stop)},Bold,,0,0,0,,"
                             + " ".join(word[2] for word in cue))
            continue
        # Split on real word edges, including gaps. Only the spoken word lights up.
        edges = sorted({point for begin,finish,_ in cue for point in (begin,finish) if point < stop} | {stop})
        for begin,finish in zip(edges,edges[1:]):
            if ass_time(begin)==ass_time(finish):
                continue
            tokens = [r"{\1c&H5EEFFF&}"+text.upper()+r"{\1c&HFFFFFF&}" if a<=begin<b else text.upper()
                      for a,b,text in cue]
            lines.append(f"Dialogue: 0,{ass_time(begin)},{ass_time(finish)},Bold,,0,0,0,,{' '.join(tokens)}")
    header = ASS_HEADER if caption_y is None else ASS_HEADER.replace(",310,1",f",{round(1920*(1-caption_y/100))},1")
    if any(re.search(r"[\u0900-\u097f]", line) for line in lines):
        header = header.replace("DejaVu Sans", "Noto Sans Devanagari")
    if not bold:
        header = header.replace(",82,", ",58,")
    return header+"\n".join(lines)+"\n"


def bold_captions(words,start,end,caption_y=None):
    return caption_script(words, start, end, caption_y, bold=True)


def render_reel(source, folder, candidate, words, credit, game=None, dimensions=None, report=None, *, source_has_audio=True, stage=None):
    from framing import shot_plan, layout_filter, prepare_shots

    start, end = candidate["start_ms"], candidate["end_ms"]
    settings = candidate.get("render_settings",{})
    srt = subtitles(words, start, end)
    (folder/"captions.srt").write_text(srt, encoding="utf-8")
    dimensions = dimensions or (16,9)
    height = 960 if game else 1920
    vf = (f"scale=1080:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
          f"pad=1080:{height}:(ow-iw)/2:(oh-ih)/2:color=0x101010,setsar=1")
    playlist = None
    if settings.get("frame") == "auto":
        if stage:
            stage("layouts")
        plan = shot_plan(source,start,end,dimensions,height,settings)
        if len(plan)==1:
            vf = layout_filter(plan[0][2],dimensions,height)
        else:
            playlist = prepare_shots(Path(source).resolve(),plan,dimensions,height,folder)
            vf = "setsar=1"
    if settings.get("frame")=="crop":
        ratio=1080/height
        pivot=float(settings.get("crop",.5))
        vf=(f"crop=w='trunc(min(iw,ih*{ratio})/2)*2':h='trunc(min(ih,iw/{ratio})/2)*2':"
            f"x='(iw-ow)*{pivot}':y='(ih-oh)/2',scale=1080:{height},setsar=1")
    overlay = ""
    if srt:
        # Keep two lines inside the upper picture, including wide fitted shots.
        picture_height = min(height, 1080 * dimensions[1] / dimensions[0])
        if settings.get("frame") == "crop" or (settings.get("frame") == "auto" and
                all(layout[0] != "contain" for _, _, layout in plan)):
            picture_height = height
        auto_y = round(((height-picture_height)/2 + min(.55*picture_height, max(180, .27*picture_height))) / 19.2)
        caption_y = auto_y if settings.get("caption_auto", "caption_y" not in settings) else settings.get("caption_y", 35)
        ass = caption_script(words, start, end, caption_y, bold=settings.get("style", "bold") == "bold")
        (folder/"captions.ass").write_text(ass, encoding="utf-8")
        overlay = ",ass=captions.ass"
    if stage:
        stage("encoding")
    command = [os.getenv("FFMPEG","ffmpeg"), "-nostdin","-v","error","-y","-ss",str(start/1000),
               "-threads","1","-i",str(Path(source).resolve())]
    if game:
        if settings.get("loop"):
            command += ["-stream_loop","-1"]
        if settings.get("game_offset_ms"):
            command += ["-ss",str(settings["game_offset_ms"]/1000)]
        command += ["-protocol_whitelist","file,pipe","-format_whitelist","mov,matroska,webm","-threads","1","-i",str(game)]
    video_stream = "0:V:0"
    if playlist:
        video_stream = "2:v:0" if game else "1:v:0"
        command += ["-f","concat","-safe","1","-threads","1","-i",str(playlist.resolve())]
    if game:
        bottom = (f"scale=1080:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                  f"pad=1080:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1")
        command += ["-filter_complex_threads","1","-filter_complex",
                    f"[{video_stream}]{vf},fps=30[top];[1:V:0]{bottom},fps=30[bottom];[top][bottom]vstack=inputs=2{overlay}[out]",
                    "-map","[out]"]
    else:
        command += ["-map",video_stream,"-filter_threads","1","-vf",vf+",fps=30"+overlay]
    volume = float(settings.get("volume",1))
    game_volume = float(settings.get("game_volume",0))
    if not source_has_audio:
        if game:
            graph = command.index("-filter_complex")+1
            if game_volume and settings.get("game_has_audio"):
                command[graph] += f";[1:a:0]volume={game_volume},apad[a]"
            else:
                command[graph] += ";anullsrc=r=48000:cl=stereo[a]"
        else:
            command += ["-filter_complex", "anullsrc=r=48000:cl=stereo[a]"]
        command += ["-map","[a]"]
    elif game and game_volume and settings.get("game_has_audio"):
        graph = command.index("-filter_complex")+1
        command[graph]+=f";[0:a:0]volume={volume}[voice];[1:a:0]volume={game_volume}[ga];[voice][ga]amix=inputs=2:duration=first:normalize=0[a]"
        command+=["-map","[a]"]
    else:
        command+=["-map","0:a:0","-af",f"volume={volume}"]
    command += ["-t",str((end-start)/1000),"-c:v","libx264","-threads","2","-preset","veryfast","-crf","23",
                "-maxrate","3600k","-bufsize","7200k","-pix_fmt","yuv420p","-c:a","aac","-b:a","128k",
                "-movflags","+faststart","-metadata","comment="+credit,"reel.mp4"]
    if report is None:
        subprocess.run(command,cwd=folder,check=True,timeout=600)
    else:
        progress_file = folder/"encode.progress"
        command[1:1] = ["-progress",str(progress_file.resolve()),"-stats_period","2"]
        deadline = time.monotonic()+600
        with subprocess.Popen(command,cwd=folder) as encoder:
            try:
                while encoder.poll() is None:
                    try:
                        encoder.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        if time.monotonic()>=deadline:
                            raise TimeoutError("Reel encode exceeded its time limit.")
                        if progress_file.exists():
                            for line in reversed(progress_file.read_text().splitlines()):
                                if line.startswith("out_time_us="):
                                    value=line.partition("=")[2]
                                    if value.isdigit():
                                        report(min(end-start,int(value)//1000))
                                    break
                if encoder.returncode:
                    raise subprocess.CalledProcessError(encoder.returncode,command)
            finally:
                if encoder.poll() is None:
                    encoder.kill()

    return bool(srt)
