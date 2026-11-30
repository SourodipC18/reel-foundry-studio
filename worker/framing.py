"""Select one stable crop only when the shot's action and detail fit inside it."""
import os
import subprocess

import numpy as np


def choose_crop(frames, fraction):
    if len(frames) < 4 or fraction >= .98:
        return None
    frames = frames.astype(np.float32)
    width = frames.shape[-1]
    window = max(1, round(width*fraction))
    delta = np.abs(np.diff(frames,axis=0))
    # A changing composition, slide or HUD should retain its full width.
    if (delta.mean(axis=(1,2)) > 35).any():
        return None
    activity = np.maximum(delta-7,0).mean(axis=1)
    edges = np.abs(np.diff(frames,axis=2,prepend=frames[:,:,:1])).mean(axis=1)
    profile = activity.mean(axis=0)
    if profile.sum()<25:
        return None
    mass = np.convolve(profile,np.ones(window),mode="valid")
    centers = np.arange(len(mass)) + window / 2
    target = np.average(np.arange(width),weights=profile)
    options = np.flatnonzero(mass >= mass.max() * .99)
    left = int(options[np.argmin(np.abs(centers[options]-target))])
    inside = slice(left,left+window)
    strong = activity.sum(axis=1)>25
    if not strong.any() or (activity[strong,inside].sum(axis=1)/activity[strong].sum(axis=1)).min()<.83:
        return None
    if edges[:,inside].sum() < .83*edges.sum():
        return None
    return (left+window*.5)/width


def portrait_view(source,start,end,dimensions,height,mode):
    width, source_height = dimensions
    fraction = (1080/height)/(width/source_height)
    fit = (f"scale=1080:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
           f"pad=1080:{height}:(ow-iw)/2:(oh-ih)/2:color=0x101010,setsar=1")
    if mode!="auto" or fraction>=.98:
        return fit
    command = [os.getenv("FFMPEG","ffmpeg"),"-nostdin","-v","error","-ss",str(start/1000),
               "-threads","1","-i",str(source),"-t",str((end-start)/1000),"-map","0:V:0","-an",
               "-filter_threads","1","-vf","fps=1,scale=96:54,format=gray","-f","rawvideo","-threads","1","pipe:1"]
    samples = np.frombuffer(subprocess.check_output(command,timeout=90),dtype=np.uint8).reshape(-1,54,96)
    center = choose_crop(samples,fraction)
    if center is None:
        return fit
    return f"crop=trunc(ih*1080/{height}/2)*2:ih:iw*{center:.6f}-ow/2:0,scale=1080:{height},setsar=1"
