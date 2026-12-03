from pathlib import Path
OUT = Path(__file__).resolve().parent
END=7
ev=[(1,2),(5,2),(9,2),(10,5)]
rows=[1,5,9,10]
def sim(mode):
    u=0;out=[]
    for s,k in ev:
        st=max(k,u);late=mode=='ring' and st+0.6>k+1;en=st+(0.58 if late else 0.98);u=en
        out.append(dict(s=s,k=k,st=st,en=en,late=late,hold=k+1 if mode=='ring' else en))
    return out
def svg(mode,title):
    W,padL,rh,top=1120,196,36,74;lane=top+4*rh+14;H=lane+52
    x=lambda v:padL+v/END*(W-padL-10);ry=lambda s:top+rows.index(s)*rh
    F='font-family="IBM Plex Sans, Arial, sans-serif"'
    o=[f'<svg aria-label="{title}" width="{W}" height="{H}" viewBox="0 0 {W} {H}">']
    o.append(f'<text x="0" y="26" {F} font-size="28" font-weight="600" fill="#2A0D45">{title}</text>')
    for k in range(END+1):o.append(f'<line x1="{x(k):.1f}" y1="{top-6}" x2="{x(k):.1f}" y2="{H-4}" stroke="#DCD2E6" stroke-width="2"/>')
    for k in range(1,END+1):o.append(f'<text x="{(x(k-1)+x(k))/2:.1f}" y="{top-12}" text-anchor="middle" {F} font-size="24" fill="#6E6478">block {k}</text>' if k in (1,) else f'<text x="{(x(k-1)+x(k))/2:.1f}" y="{top-12}" text-anchor="middle" {F} font-size="24" fill="#6E6478">{k}</text>')
    for s in rows:
        y=ry(s);o.append(f'<text x="0" y="{y+rh-12}" {F} font-size="24" fill="#5E5468">sector {s//4+1} · ch {s%4+1}</text>')
        o.append(f'<rect x="{x(0):.1f}" y="{y+3}" width="{x(END)-x(0):.1f}" height="{rh-6}" fill="#ECE7F2"/>')
    for j in sim(mode):
        y=ry(j['s'])
        o.append(f'<rect x="{x(j["k"]-1):.1f}" y="{y+3}" width="{x(j["k"])-x(j["k"]-1):.1f}" height="{rh-6}" fill="#57068C"/>')
        o.append(f'<rect x="{x(j["k"]):.1f}" y="{y+9}" width="{x(j["hold"])-x(j["k"]):.1f}" height="{rh-18}" fill="#C9A8E6"/>')
        c='#B3261E' if j['late'] else '#B4570F'
        o.append(f'<line x1="{x(j["st"]):.1f}" y1="{y+rh-3}" x2="{x(j["st"]):.1f}" y2="{lane+4}" stroke="{c}" stroke-width="2" stroke-dasharray="5 5"/>')
        cx,cy=x(j['en']),y+rh/2
        o.append(f'<path d="M{cx-9:.1f} {cy-9:.1f}l18 18m0-18l-18 18" stroke="#B3261E" stroke-width="5"/>' if j['late'] else f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="10" fill="#B4570F" stroke="#FFFFFF" stroke-width="2"/>')
        w=x(j['en'])-x(j['st'])
        o.append(f'<rect x="{x(j["st"])+1:.1f}" y="{lane+4}" width="{w-2:.1f}" height="38" rx="5" fill="{c}"/>')
        o.append(f'<text x="{x(j["st"])+w/2:.1f}" y="{lane+31}" text-anchor="middle" {F} font-size="22" font-weight="600" fill="#FFFFFF">{"lost" if j["late"] else "S%d·%d"%(j["s"]//4+1,j["s"]%4+1)}</text>')
    o.append(f'<text x="0" y="{lane+31}" {F} font-size="24" font-weight="600" fill="#2A0D45">search unit</text>')
    o.append('</svg>');return '\n'.join(o)
open(OUT/'tl_ring.svg','w').write(svg('ring','Ring of 2 blocks: a block is kept one period'))
open(OUT/'tl_pool.svg','w').write(svg('pool','Pool of buffers, same memory: a block is kept until answered'))
for m in ('ring','pool'):print(m,[(round(j['en']-j['k'],2),j['late']) for j in sim(m)])
