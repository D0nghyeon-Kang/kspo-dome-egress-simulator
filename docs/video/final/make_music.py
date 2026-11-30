# 직접 합성한 배경 음악(저작권 문제 없음): 밝은 C장조, 100 BPM, I–V–vi–IV
import numpy as np, wave
SR=44100; BPM=100; beat=60/BPM; bar=4*beat
DUR=56.0; N=int(SR*DUR); out=np.zeros((N,2))
rng=np.random.default_rng(7)
def note_hz(m): return 440*2**((m-69)/12)
def env(n,a=0.005,d=0.25,s=0.0,r=0.05):
    t=np.arange(n)/SR; e=np.minimum(1,t/a)*np.exp(-t/d); return e*(1-s)+s
def add(sig,start,pan=0.0,g=1.0):
    i=int(start*SR); j=min(N,i+len(sig))
    if i>=N: return
    out[i:j,0]+=sig[:j-i]*g*(1-pan)*0.5*2**0.5
    out[i:j,1]+=sig[:j-i]*g*(1+pan)*0.5*2**0.5
def pluck(m,length=0.9):
    f=note_hz(m); n=int(SR*length); p=int(SR/f); buf=rng.uniform(-1,1,p); y=np.zeros(n)
    for k in range(n):
        y[k]=buf[k%p]; buf[k%p]=0.996*0.5*(buf[k%p]+buf[(k+1)%p])
    return y*env(n,0.002,0.45)
def pad(ms,length):
    n=int(SR*length); t=np.arange(n)/SR; y=np.zeros(n)
    for m in ms:
        f=note_hz(m)
        for det in (-0.12,0.12):
            ph=2*np.pi*f*2**(det/12)*t; y+=(2/np.pi)*np.arcsin(np.sin(ph))*0.5
    a=np.minimum(1,t/0.6)*np.minimum(1,(length-t)/0.6)
    # 아주 부드러운 저역 통과
    k=np.exp(-np.arange(200)/40); k/=k.sum(); y=np.convolve(y,k,'same')
    return y*a/len(ms)
def kick():
    n=int(SR*0.25); t=np.arange(n)/SR; f=110*np.exp(-t*18)+45
    return np.sin(2*np.pi*np.cumsum(f)/SR)*np.exp(-t*14)
def hat():
    n=int(SR*0.05); x=rng.normal(0,1,n); x=np.diff(np.concatenate([[0],x])); return x*np.exp(-np.arange(n)/SR*90)*0.35
chords=[[60,64,67],[55,59,62,67],[57,60,64],[53,57,60,65]]  # C G Am F
roots=[48,43,45,41]
t0=0.0; ci=0
while t0<DUR-0.1:
    c=chords[ci%4]
    add(pad([m+12 for m in c],bar+0.4),t0,0,0.22)
    add(pluck(roots[ci%4],1.6),t0,0,0.35); add(pluck(roots[ci%4],1.6),t0+2*beat,0,0.25)
    arp=[c[0]+12,c[1]+12,c[2]+12,c[1]+12,c[0]+24,c[2]+12,c[1]+12,c[2]+12]
    for k,m in enumerate(arp):
        add(pluck(m,0.7),t0+k*beat/2,0.35 if k%2 else -0.35,0.22)
    if t0>=bar*2-0.01:   # 두 마디 뒤부터 리듬
        for b in range(4):
            if b in (0,2): add(kick(),t0+b*beat,0,0.32)
            add(hat(),t0+b*beat+beat/2,0.2,0.5)
    t0+=bar; ci+=1
# 페이드
t=np.arange(N)/SR; fade=np.minimum(1,t/1.2)*np.minimum(1,(DUR-t)/3.0); out*=fade[:,None]
out/=np.abs(out).max(); out*=0.7
pcm=(out*32767).astype('<i2')
with wave.open('/tmp/vid/audio/music.wav','wb') as w:
    w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm.tobytes())
print("ok", DUR)
