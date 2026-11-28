import numpy as np
from PIL import Image, ImageFilter
for mode in ('dark','light'):
    im=Image.open(f'/tmp/room/raw_{mode}.png').convert('RGB')
    a=np.asarray(im).astype(np.float32)/255
    # bloom from bright areas
    lum=a.mean(2,keepdims=True); bright=np.clip((lum-(.62 if mode=='dark' else .85))*3,0,1)*a
    bl=np.asarray(Image.fromarray((bright*255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(60))).astype(np.float32)/255
    bl2=np.asarray(Image.fromarray((bright*255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(18))).astype(np.float32)/255
    # defocus
    d=np.asarray(im.filter(ImageFilter.GaussianBlur(16))).astype(np.float32)/255
    out=d+bl*(1.1 if mode=='dark' else .35)+bl2*(.5 if mode=='dark' else .15)
    if mode=='dark': out=out*1.0
    else: out=out*0.97+0.02
    H,W=out.shape[:2]; yy,xx=np.mgrid[0:H,0:W]; v=((xx/W-.5)**2+(yy/H-.5)**2)
    out*= (1-(0.9 if mode=='dark' else .25)*v)[...,None]
    out=out+np.random.default_rng(3).normal(0,.008,(H,W,1))
    Image.fromarray((np.clip(out,0,1)*255).astype(np.uint8)).save(f'/home/claude/atlas/static/img/bg-{mode}.jpg',quality=82,optimize=True,progressive=True)
    t=Image.fromarray((np.clip(out,0,1)*255).astype(np.uint8)); t.thumbnail((1000,700)); t.save(f'/tmp/room/q_{mode}.png')
