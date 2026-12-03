from pathlib import Path
import glob, numpy as np, matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import PolyCollection
TY={'float':'<f4','double':'<f8','uchar':'u1','int':'<i4','uint':'<u4'}
def ply(p):
    b=open(p,'rb').read(); h,_,body=b.partition(b'end_header\n'); vp=[];nv=nf=0;cur=None;fl=None
    for ln in h.decode().splitlines():
        t=ln.split()
        if t[:2]==['element','vertex']: nv=int(t[2]);cur='v'
        elif t[:2]==['element','face']: nf=int(t[2]);cur='f'
        elif t[0]=='property' and cur=='v': vp.append((t[2],TY[t[1]]))
        elif t[0]=='property' and cur=='f': fl=(TY[t[2]],TY[t[3]])
    v=np.frombuffer(body,dtype=np.dtype(vp),count=nv); off=v.nbytes
    assert fl==('u1','<i4')
    f=np.frombuffer(body,dtype=np.dtype([('n','u1'),('i','<i4',3)]),count=nf,offset=off)['i']
    return np.stack([v['x'],v['y'],v['z']],1),f
polys=[]
for p in glob.glob('examples/data/denver/meshes/*.ply'):
    if 'Terrain' in p: continue
    v,f=ply(p); polys.extend(v[f][:,:,:2])
z=np.load('examples/aoa_detect/data/denver_pool.npz'); pos=z['pos']; home=z['home']; g=z['gnb']; yaws=z['yaws']
fig,ax=plt.subplots(figsize=(6,7),dpi=200); fig.patch.set_facecolor('#F7F5FA'); ax.set_facecolor('#F7F5FA')
ax.add_collection(PolyCollection(polys,facecolor='#8F84A3',edgecolor='none'))
cols=['#57068C','#138A80','#1F5FA8']
for s in range(3):
    m=home==s; ax.scatter(pos[m,0],pos[m,1],s=2.2,c=cols[s],alpha=.55,lw=0)
for s,y in enumerate(yaws):
    ax.plot([g[0],g[0]+500*np.cos(y)],[g[1],g[1]+500*np.sin(y)],color=cols[s],lw=4,solid_capstyle='round')
ax.scatter([g[0]],[g[1]],s=260,marker='^',c='#2A0D45',zorder=5,edgecolors='white',linewidths=1.5)
R=2100; ax.set_xlim(pos[:,0].min()-60,pos[:,0].max()+60); ax.set_ylim(pos[:,1].min()-160,pos[:,1].max()+60); ax.set_aspect('equal'); ax.axis('off')
X1=pos[:,0].max(); Y0=pos[:,1].min()-110; ax.plot([X1-1000,X1],[Y0]*2,color='#2A0D45',lw=3); ax.text(X1-500,Y0+40,'1 km',ha='center',fontsize=14,color='#2A0D45')
fig.savefig(str(Path(__file__).resolve().parent / 'site_map.png'),bbox_inches='tight',pad_inches=0.05,facecolor=fig.get_facecolor())
print(len(polys),g,yaws)
