import subprocess,time,sys,os,numpy as np
sys.path.insert(0,".")
from app.cinema import composer
G=composer.grade_filter("day","cinematic")+",format=yuv420p"
def go(label,extra_g=[],x=None,th="1",vf=G,noise=True):
    x=x or composer.LEAN_X264[1]
    p=subprocess.Popen(["ffmpeg","-nostdin","-v","error",*extra_g,"-y","-threads","1","-f","rawvideo","-pix_fmt","rgb24","-s","1280x720","-r","24","-i","pipe:0","-vf",vf,"-c:v","libx264","-preset","veryfast","-crf","16","-threads",th,"-x264-params",x,"-an","/tmp/e.mp4"],stdin=subprocess.PIPE)
    f=np.zeros((720,1280,3),np.uint8); rng=np.random.default_rng(1); m=0; n=0
    for i in range(96):
        if noise: f[::8]=rng.integers(0,255,f[::8].shape,np.uint8)
        p.stdin.write(f.tobytes())
        s=dict(l.split(":",1) for l in open(f"/proc/{p.pid}/status").read().splitlines()); m=max(m,int(s["RssAnon"].split()[0])//1024); n=max(n,int(s["Threads"]))
    p.stdin.close(); p.wait(); print(label,m,"MB threads",n)
print("cpus",os.cpu_count(),open("/sys/kernel/mm/transparent_hugepage/enabled").read().strip(),flush=True)
F=["-filter_threads","1"]
for name,env in (("default",{}),("arena1",{"MALLOC_ARENA_MAX":"1"}),("lean",{"MALLOC_ARENA_MAX":"1","MALLOC_TRIM_THRESHOLD_":"65536","MALLOC_MMAP_THRESHOLD_":"65536"})):
    for k in ("MALLOC_ARENA_MAX","MALLOC_TRIM_THRESHOLD_","MALLOC_MMAP_THRESHOLD_"): os.environ.pop(k,None)
    os.environ.update(env); print(name,flush=True)
    go("  base",F); go("  +complex1",F+["-filter_complex_threads","1"]); go("  no grade",F,vf="format=yuv420p"); go("  x264 threads=1 la=1",F,x=composer.LEAN_X264[1]+":threads=1:lookahead-threads=1")
