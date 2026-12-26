import subprocess,time,sys,os,numpy as np
sys.path.insert(0,".")
from app.cinema import composer
G=composer.grade_filter("day","cinematic")+",format=yuv420p"
def go(label,extra_g=[],x=None,th="1",vf=G,noise=True):
    x=x or composer.LEAN_X264[1]
    p=subprocess.Popen(["ffmpeg","-nostdin","-v","error",*extra_g,"-y",*INP,"-f","rawvideo","-pix_fmt","rgb24","-s","1280x720","-r","24","-i","pipe:0","-vf",vf,"-c:v","libx264","-preset","veryfast","-crf","16","-threads",th,"-x264-params",x,"-an","/tmp/e.mp4"],stdin=subprocess.PIPE)
    f=np.zeros((720,1280,3),np.uint8); rng=np.random.default_rng(1); m=0; n=0
    for i in range(96):
        if noise: f[::8]=rng.integers(0,255,f[::8].shape,np.uint8)
        p.stdin.write(f.tobytes())
        s=dict(l.split(":",1) for l in open(f"/proc/{p.pid}/status").read().splitlines()); m=max(m,int(s["RssAnon"].split()[0])//1024); n=max(n,int(s["Threads"]))
    names=sorted(open(f"/proc/{p.pid}/task/{t}/comm").read().strip() for t in os.listdir(f"/proc/{p.pid}/task"))
    big=[]
    cur=None
    for l in open(f"/proc/{p.pid}/smaps"):
        if "-" in l.split()[0] and ":" not in l.split()[0]: cur=l.split()[-1] if len(l.split())>5 else "anon"; 
        elif l.startswith("Anonymous:") and int(l.split()[1])>4000: big.append((int(l.split()[1])//1024,cur))
    p.stdin.close(); p.wait(); print(label,m,"MB threads",n,names,sorted(big,reverse=True)[:8],flush=True)

INP=["-threads","1"]
print("cpus",os.cpu_count(),[l for l in open("/proc/cpuinfo") if "model name" in l][0].strip(),flush=True)
F=["-filter_threads","1"]
os.environ.update({"MALLOC_ARENA_MAX":"1","MALLOC_TRIM_THRESHOLD_":"65536","MALLOC_MMAP_THRESHOLD_":"65536"})
L=composer.LEAN_X264[1]
go("base",F)
INP=["-threads","1","-thread_queue_size","1"]
go("queue1",F); go("queue1 nograde",F,vf="format=yuv420p"); go("queue1 no mbtree",F,x=L+":mbtree=0"); go("queue1 la0",F,x="rc-lookahead=0:sync-lookahead=0:ref=1:bframes=0"); go("queue1 noasm",F,x=L+":asm=0")
os.sched_setaffinity(0,{0,1}); go("queue1 2cpu",F)
os.sched_setaffinity(0,{0}); go("queue1 1cpu",F)
