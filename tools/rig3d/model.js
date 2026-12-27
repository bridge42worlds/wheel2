// Millimetres, Y up. Wheel roots face inward. Their local X is the tangent
// at the top, local Z points towards the static witness.
const T=THREE, PI=Math.PI, tau=2*PI, rad=PI/180, V=(...a)=>new T.Vector3(...a);
const scene=new T.Scene(), camera=new T.PerspectiveCamera(35,16/9,1,11000);
const params=new URLSearchParams(location.search), filming=params.has('film');
const renderer=new T.WebGLRenderer({antialias:true,alpha:true,preserveDrawingBuffer:filming,powerPreference:'high-performance'});
renderer.outputEncoding=T.sRGBEncoding;
renderer.toneMapping=T.ACESFilmicToneMapping;renderer.toneMappingExposure=.86;
renderer.physicallyCorrectLights=true;
renderer.shadowMap.enabled=true;
renderer.shadowMap.type=T.PCFSoftShadowMap;
renderer.setClearColor(0x000000,0);
document.querySelector('#scene').appendChild(renderer.domElement);
let seed=384;
function rand(){seed=(1664525*seed+1013904223)>>>0;return seed/4294967296}
function tex(w,h,draw,color=true){
 const c=document.createElement('canvas');c.width=w;c.height=h;
 draw(c.getContext('2d'),w,h);
 const t=new T.CanvasTexture(c);t.anisotropy=8;
 if(color)t.encoding=T.sRGBEncoding;
 t.wrapS=t.wrapT=T.RepeatWrapping;
 return t;
}
const environment=tex(1024,512,(ctx,w,h)=>{
 const grad=ctx.createLinearGradient(0,0,0,h);
 [[0,'#b4cbdb'],[.31,'#9faabc'],[.49,'#354958'],[.53,'#192430'],[.68,'#435264'],[1,'#202932']].forEach(([s,c])=>grad.addColorStop(s,c));
 ctx.fillStyle=grad;ctx.fillRect(0,0,w,h);
 for(const [x,y,ww,hh,c] of [[30,152,190,82,'#fff4dd'],[260,75,150,160,'#e6efff'],[500,165,190,36,'#ffffff'],[810,100,44,230,'#c7e7ff'],[900,184,98,50,'#fff1cf'],[0,12,1024,45,'#ecfaff']]){
  ctx.fillStyle=c;ctx.fillRect(x,y,ww,hh);
 }
});
environment.mapping=T.EquirectangularReflectionMapping;
const pmrem=new T.PMREMGenerator(renderer);
scene.environment=pmrem.fromEquirectangular(environment).texture;
pmrem.dispose();
const mat=(color,metalness=0,roughness=.5,p={})=>new T.MeshStandardMaterial({color,metalness,roughness,envMapIntensity:.83,...p});
const basic=(color,options={})=>new T.MeshBasicMaterial({color,...options});
const silver=mat(0xc8d3db,.86,.27),dark=mat(0x293744,.77,.33), black=mat(0x10171e,.13,.59);
const satin=mat(0x6c8291,.84,.29), white=mat(0xd2d5cf,.04,.51), ivory=mat(0xf5f2e8,.02,.66);
const opaqueRubber=mat(0x1f282e,.08,.59),teal=mat(0x008b88,.38,.34), gold=mat(0xe2a554,.72,.29);
const wireR=mat(0xc03127,.15,.37),wireB=mat(0x10121a,.05,.53),signalA=mat(0x12abab,.1,.47),signalB=mat(0x9472ce,.12,.45);
const pcb=mat(0x643497,.28,.32),chip=mat(0x111217,.35,.41),blue=mat(0x10628b,.27,.34),olive=mat(0x174939,.32,.31);
const amber=mat(0xd78130,.46,.37), red=mat(0xa52419,.18,.29),led=basic(0xff5134),ledG=basic(0x6affcd);
const ledTex=tex(64,64,ctx=>{
 const r=ctx.createRadialGradient(32,32,1,32,32,32);
 for(const [f,c] of [[0,'rgba(255,255,255,1)'],[.18,'rgba(255,255,255,.5)'],[.5,'rgba(255,255,255,.12)'],[1,'rgba(255,255,255,0)']])r.addColorStop(f,c);
 ctx.fillStyle=r;ctx.fillRect(0,0,64,64);
});
const sprites=new Map();
function diode(g,x,y,z,green=false,s=1){
 box(g,x,y,z,2*s,1.5*s,1*s,green?ledG:led);
 if(!sprites.has(green))sprites.set(green,new T.SpriteMaterial({map:ledTex,color:green?0x40ffb0:0xff321b,blending:T.AdditiveBlending,depthWrite:false,transparent:true}));
 const l=new T.Sprite(sprites.get(green));l.position.set(x,y,z+1.1*s);l.scale.setScalar(13*s);g.add(l);
}
const brushed=tex(1024,1024,(ctx,w,h)=>{
 ctx.fillStyle='#b7c3cc';ctx.fillRect(0,0,w,h);
 for(let j=0;j<3200;j++){
  ctx.strokeStyle=rand()<.5?'rgba(25,33,42,.07)':'rgba(246,250,255,.12)';
  ctx.lineWidth=.2+rand()*.75;ctx.beginPath();ctx.arc(w/2,h/2,rand()*780,0,tau);ctx.stroke();
 }
});
const plate=mat(0xe7edf0,.75,.38,{map:brushed});
const woodMap=tex(512,1024,(c,w,h)=>{
 c.fillStyle='#986044';c.fillRect(0,0,w,h);
 for(let j=0;j<3200;j++){
  const x=rand()*w, y=rand()*h, len=rand()*610;
  c.strokeStyle=rand()<.46?'rgba(225,153,98,.14)':'rgba(42,12,5,.11)';
  c.lineWidth=.3+rand()*2;c.beginPath();c.moveTo(x,y);
  for(let yy=y;yy<y+len;yy+=8)c.lineTo(x+2.6*Math.sin(x*.09+yy*.023)+5*Math.sin(x*.07+yy*.009),yy);
  c.stroke();
 }
});
const wood=mat(0xf5d5b1,.03,.56,{map:woodMap});
const weave=tex(256,256,(ctx,w,h)=>{
 const img=ctx.createImageData(w,h);
 for(let i=0;i<w*h;i++){
  const u=i%w,v=i>>8,n=181+30*Math.cos(PI*u*.5)*Math.sin(PI*v*.5)+rand()*48;
  img.data.set([n,n,n,255],4*i);
 }
 ctx.putImageData(img,0,0);
},false);weave.repeat.set(8,8);
const cloth=mat(0xb38548,.03,.87,{bumpMap:weave,bumpScale:.6});
const foam=mat(0xf2e8d3,0,.94,{bumpMap:weave,bumpScale:.35});
const cache=new Map();
function geo(key,fn){if(!cache.has(key))cache.set(key,fn());return cache.get(key)}
const cube=new T.BoxGeometry(1,1,1);
function group(parent,x=0,y=0,z=0){const o=new T.Group();parent.add(o);o.position.set(x,y,z);return o;}
function put(g,geometry,m,x,y,z){
 const o=new T.Mesh(geometry,m);o.position.set(x,y,z);g.add(o);
 o.castShadow=!m.transparent&&!m.isMeshBasicMaterial;o.receiveShadow=!m.isMeshBasicMaterial;
 return o;
}
function box(g,x,y,z,w,h,d,m){
 const o=put(g,cube,m,x,y,z);o.scale.set(w,h,d);return o;
}
// Rounded rectangular solid with continuous radial normals at the corners.
function soft(g,x,y,z,w,h,d,r,m){
 const geometry=geo(['round',w,h,d,r].join(','),()=>{
  const shape=new T.BoxGeometry(w,h,d,5,5,5),p=shape.attributes.position,n=shape.attributes.normal;
  for(let i=0;i<p.count;i++){
   const v=V().fromBufferAttribute(p,i);
   for(const key of ['x','y','z']){
    const len={x:w,y:h,z:d}[key]/2;
    const a=Math.abs(v[key]);
    v[key]=Math.sign(v[key])*(a>len*.79?len:a>len*.39?len-r*.39:len-r);
   }
   const b=V(w/2-r,h/2-r,d/2-r),c=v.clone().clamp(b.clone().negate(),b);
   const u=v.sub(c).normalize();c.addScaledVector(u,r);
   p.setXYZ(i,c.x,c.y,c.z);n.setXYZ(i,u.x,u.y,u.z);
  }
  return shape;
 });
 return put(g,geometry,m,x,y,z);
}
function cyl(g,x,y,z,r,h,m,axis='z',n=32){
 const o=put(g,geo('c'+n,()=>new T.CylinderGeometry(1,1,1,n)),m,x,y,z);
 o.scale.set(r,h,r);
 if(axis==='z')o.rotation.x=PI/2;
 if(axis==='x')o.rotation.z=PI/2;
 return o;
}
function hoop(g,x,y,z,r,wire,m,seg=80){
 return put(g,geo([r,wire,seg].join('|'),()=>new T.TorusGeometry(r,wire,10,seg)),m,x,y,z);
}
function tube(g,pts,r,m,loop=false,n=0){
 const path=new T.CatmullRomCurve3(pts.map(a=>V(...a)),loop);
 return put(g,new T.TubeGeometry(path,n||Math.max(16,pts.length*4),r,7,loop),m,0,0,0);
}
function screw(g,x,y,z,r=2){
 cyl(g,x,y,z,r,r*.76,silver,'z',12);cyl(g,x,y,z+r*.39,r*.53,.1,dark,'z',6);
}
function polar(g,a,r,z){
 const o=group(g,r*Math.sin(a),r*Math.cos(a),z);o.rotation.z=-a;return o;
}
const decals=new Map();
function stamp(g,x,y,z,w,h,word,color='#ffffff',size=52,bg=null){
 const key=[word,color,size,bg].join();
 if(!decals.has(key)){
  const map=tex(512,128,(ctx,W,H)=>{
   if(bg){ctx.fillStyle=bg;ctx.fillRect(0,0,W,H)}
   ctx.fillStyle=color;ctx.font='bold '+size+'px Consolas, monospace';ctx.textAlign='center';ctx.textBaseline='middle';
   ctx.fillText(word,W/2,H/2,W-8);
  });
  decals.set(key,basic(0xffffff,{map,transparent:!bg,depthWrite:!!bg,toneMapped:false}));
 }
 const p=put(g,geo('label',()=>new T.PlaneGeometry(1,1)),decals.get(key),x,y,z);
 p.scale.set(w,h,1);p.renderOrder=1;return p;
}
// Preserve the logical owner of every pickable part, including individual
// instances sharing a single draw call on different circuit boards.
function component(node,key){node.userData.component=key;return node}
function partOf(node){
 for(let n=node;n;n=n.parent)if(n.userData.component)return n.userData.component;
 return null;
}
function tagSince(g,start,key){
 for(const child of g.children.slice(start))if(!child.userData.component)component(child,key);
}
function batch(root){
 root.updateWorldMatrix(true,true);
 const parts=new Map(),inv=root.matrixWorld.clone().invert();
 root.traverse(o=>{
  if(!o.isMesh||o.material.transparent||o.isInstancedMesh)return;
  const k=o.material.uuid+o.geometry.uuid;
  if(!parts.has(k))parts.set(k,[]);
  parts.get(k).push(o);
 });
 for(const list of parts.values()){
  if(list.length<3)continue;
  const h=list[0],o=new T.InstancedMesh(h.geometry,h.material,list.length);
  o.castShadow=h.castShadow;o.receiveShadow=h.receiveShadow;
  if(!filming)o.userData.owners=list.map(mesh=>partOf(mesh));
  list.forEach((mesh,i)=>{o.setMatrixAt(i,inv.clone().multiply(mesh.matrixWorld));mesh.parent.remove(mesh)});
  o.frustumCulled=false;root.add(o);
 }
}
function lamp(x,y,z,c,strength,shadow=false){
 const l=new T.DirectionalLight(c,strength);
 l.position.set(x,y,z);l.target.position.set(0,260,0);scene.add(l,l.target);
 if(shadow){
  l.castShadow=true;l.shadow.mapSize.set(2048,2048);
  Object.assign(l.shadow.camera,{left:-720,right:720,bottom:-630,top:630,near:50,far:3600});
  l.shadow.bias=-.00009;l.shadow.normalBias=.4;l.shadow.radius=3;
 }
}
scene.add(new T.HemisphereLight(0xc8e8ff,0xe9bc90,.37));
lamp(740,1500,950,0xffefd9,1.58,true);
lamp(-920,790,-710,0x96d7ff,1.35);
lamp(-610,580,860,0xc2dcff,.43);
lamp(90,1000,-1360,0xffc084,.66);
const groundMap=tex(1024,1024,(ctx,w,h)=>{
 ctx.fillStyle='#243645';ctx.fillRect(0,0,w,h);
 ctx.strokeStyle='#2e4051';ctx.lineWidth=1.6;
 for(let i=0;i<=8;i++){ctx.beginPath();ctx.moveTo(i*128,0);ctx.lineTo(i*128,h);ctx.moveTo(0,i*128);ctx.lineTo(w,i*128);ctx.stroke()}
 ctx.fillStyle='#4b6171';
 for(let i=0;i<8;i++)for(let j=0;j<8;j++){ctx.fillRect(i*128-5,j*128-1,10,2);ctx.fillRect(i*128-1,j*128-5,2,10)}
});
groundMap.repeat.set(35,35);
const floor=put(scene,new T.PlaneGeometry(28000,28000),mat(0xd2e0ec,.12,.83,{map:groundMap}),0,0,0);floor.rotation.x=-PI/2;floor.castShadow=false;
scene.fog=new T.FogExp2(0x0d1d2c,.00027);
const smudge=tex(128,128,c=>{
 const t=c.createRadialGradient(64,64,0,64,64,64);
 t.addColorStop(0,'rgba(0,0,0,1)');t.addColorStop(.4,'rgba(0,0,0,.6)');t.addColorStop(1,'rgba(0,0,0,0)');
 c.fillStyle=t;c.fillRect(0,0,128,128);
});
function shade(g,x,y,z,w,h,opacity,horizontal=false){
 const o=put(g,geo('shade',()=>new T.PlaneGeometry(1,1)),basic(0x060c11,{map:smudge,opacity,transparent:true,depthWrite:false}),x,y,z);
 o.scale.set(w,h,1);o.castShadow=false;if(horizontal)o.rotation.x=-PI/2;return o;
}
shade(scene,0,.18,0,1660,1000,.55,true);
const H=390,R=165,GAP=450;
function motor(g,num){
 // Two bearing blocks and a jaw coupling on the outboard part of the shaft.
 const frame=component(group(g),'frame');
 for(const side of [-1,1]){
  const x=side*206;
  soft(frame,x,-(H+32)/2,-67,28,H-32,36,2.3,wood);
  soft(frame,x,-H+4,-67,32,8,39,1.5,black);
  shade(frame,x,-H+.38,-67,116,100,.87,true);
  for(const y of [-53,-71])screw(frame,x,y,-47.6,3);
  const brace=soft(frame,x-side*45,-114,-66,18,128,23,1.7,wood);brace.rotation.z=side*PI/4;
 }
 soft(frame,0,-52,-67,46,449,48,2,wood).rotation.z=PI/2;
 soft(frame,0,-45,-133,55,30,204,2,wood);
 let begin=frame.children.length;
 for(const offset of [-36,-102]){
  soft(frame,0,-24,offset,63,8,19,2,satin);
  soft(frame,0,-12,offset,34,20,16,3,teal);
  cyl(frame,0,0,offset,19,16,teal);
  for(const s of [-1,1]){
   cyl(frame,0,0,offset+s*8,14.7,3,dark);cyl(frame,0,0,offset+s*9,10,4,silver);
   cyl(frame,0,0,offset+s*11,6.2,1,dark);
   cyl(frame,s*24,-18,offset,4.6,4,silver,'y',6);
  }
 }
 cyl(frame,0,0,-63,4,147,silver);
 tagSince(frame,begin,'shaft');begin=frame.children.length;
 cyl(frame,0,0,-138,10.5,26,dark);
 cyl(frame,0,0,-138,11,7,red);
 for(const s of [-1,1]){cyl(frame,0,0,-138+9*s,11.4,11,silver);cyl(frame,0,10,-138+9*s,2.3,3,dark,'y',8)}
 cyl(frame,0,0,-155,4,16,silver);
 tagSince(frame,begin,'coupler');begin=frame.children.length;
 soft(frame,0,-4,-164,47,48,4,2,satin);
 for(const x of [-16,16])for(const y of [-16,16])screw(frame,x,y,-161,2.7);
 cyl(frame,0,0,-180,18.5,29,satin,'z',48);
 for(const z of [-166,-171,-191,-194])cyl(frame,0,0,z,18.9,1.2,dark,'z',48);
 cyl(frame,0,0,-221,18,52,silver,'z',48);
 for(const z of [-201,-240])cyl(frame,0,0,z,18.35,2,dark);
 cyl(frame,0,0,-248,17,6,black);
 cyl(frame,0,0,-252,7,3,satin);
 for(let k=0;k<12;k++)box(polar(frame,k*tau/12,18,-232),0,0,0,3,.6,8,dark);
 soft(frame,0,-25,-211,40,13,48,2,dark);
 for(const z of [-205,-222])hoop(frame,0,0,z,18.5,1,black,48);
 tagSince(frame,begin,'motor'+num);
 // The two stationary motor leads are routed together with the control panel in drive.js.
 for(const side of [-1,1]) {
  screw(frame,side*120,-67,-42,2.85);
  screw(frame,side*205,-157,-48,2.8);
 }
 batch(frame);return frame;
}
function battery(g,x,y){
 const pack=component(group(g,x,y,13),x<0?'battery':'coilBattery');
 shade(pack,0,0,-9.85,89,116,.65);
 soft(pack,0,0,0,46,82,14,3,black);
 for(const s of [-1,1]){
  cyl(pack,s*10,0,8,9.25,65,matCell,'y');
  cyl(pack,s*10,33,8,7,1,silver,'y');
  for(const b of [-1,1])cyl(pack,s*10,30*b,8,9.34,2,black,'y');
  box(pack,s*10,0,17.15,3.8,51,.3,graphite);
 }
 for(const v of [-21,21])soft(pack,0,v,9,48,6.5,20,1.6,opaqueRubber);
 stamp(pack,0,0,17.6,36,10,'2 × 18650','#ecf5ff',68,'#202a31');
}
const matCell=mat(0x516571,.4,.34),graphite=mat(0x425563,.4,.46);
function converter(g,x,y,coil,volts='3.30'){
 const d=component(group(g,x,y,12),volts==='5.00'?'step5':coil?'coilBridge':'dc');
 shade(d,0,0,-8.8,86,50,.85);
 soft(d,0,0,0,58,30,2,1,coil?olive:blue);
 for(const sx of [-1,1])for(const sy of [-1,1]){
  cyl(d,25*sx,11*sy,-5,2.5,8,gold);screw(d,25*sx,11*sy,2,1.6);
 }
 for(const xx of [-18,18]){
  cyl(d,xx,5,6,5,10,dark);cyl(d,xx,5,11.2,4.7,.6,silver);
  box(d,xx,-7,4,10,9,7,teal);for(const n of [-1,1])screw(d,xx+n*2.2,-7,8,1.3);
 }
 if(coil){
  for(let i=-3;i<=3;i++)box(d,3*i,0,4,1.8,21,8,satin);
 }else{
  cyl(d,0,6,4,6.5,6,dark);hoop(d,0,6,7,3.7,1.7,amber,18);
  box(d,0,-6,5,22,9,9,chip);stamp(d,0,-6,10,20,9,volts,'#ff6452',108,'#331111');
 }
 diode(d,12,10,3);
}
function rimElectronics(g){
 battery(g,-61,15);battery(g,61,-15);
 converter(g,0,86,false);converter(g,0,-86,true);
 for(const s of [-1,1]){
  tube(g,[[-61+s*5,54,16],[-52,75+s*3,18],[-30,78+s*3,21],[-20,77+s*3,15]],1.25,s>0?wireR:wireB);
  tube(g,[[61+s*5,-54,16],[54,-74+s*3,20],[27,-78+s*3,18],[20,-77+s*3,15]],1.25,s>0?wireR:wireB);
  tube(g,[[19,79+s*2,18],[32,99+s*2,21],[15,123+s*2,16],[s*3,151,10],[s*3,176+s,13]],1.2,s>0?wireR:wireB);
  tube(g,[[-18,-78+s*2,18],[-38,-99+s*2,18],[-15,-120+s*3,16],[s*3,-156,13],[s*3,-176-s,14]],1.25,s>0?wireR:wireB);
 }
 const reg=component(group(g,50,63,10),'coilAgent');
 soft(reg,0,0,0,24,32,2,1,blue);box(reg,0,0,3,18,22,5,silver);
 for(let i=-3;i<=3;i++)box(reg,i*2.5,0,6,1,18,4,dark);
 diode(reg,9,13,2,true);
 for(const s of [-1,1]){
  tube(g,[[48+s*3,48,14],[37+s*2,21,15],[34+s*2,-31,12],[18+s*2,-75,16]],.82,s>0?wireR:wireB);
 }
 for(let k=0;k<6;k++){
  const a=(k*60+30)*rad;
  const q=component(polar(g,a,127,9),g.userData.component==='wheel1'?'aerial'+k:'aerial');
  soft(q,0,0,0,33,8,3,1.35,black);
  box(q,0,-.5,1.6,30,4,.3,graphite);
  tube(q,[[16,0,0],[21,4,1],[18,12,2],[5,19,1],[0,32,0]],.72,black);
  for(const offset of [-11,11])box(q,offset,0,1.75,2,8,.6,opaqueRubber);
 }
}
function sensor(g,i,pin){
 const p=component(polar(g,(i+.5)*tau/24,R,2.8),'sensor'+(i+1));
 soft(p,0,0,0,15.5,12.8,1.25,.57,pcb);
 for(const side of [1,-1]){
  const n=side>0?7:5;
  for(let k=0;k<n;k++){
   const x=(k-(n-1)/2)*2.07;
   cyl(p,x,side*5.05,.72,.79,.22,gold,'z',10);
   cyl(p,x,side*5.05,.86,.47,.16,k<2?dark:silver,'z',10);
  }
  cyl(p,side*5.9,-2.63,.69,1.17,.25,gold,'z',12);
  cyl(p,side*5.9,-2.63,.84,.84,.25,chip,'z',12);
 }
 for(let n=-2;n<=2;n++)box(p,n*1.1,.4,.66,.12,7,.1,gold);
 box(p,0,.5,1.14,3.6,3.3,.98,chip);cyl(p,-1.2,-.47,1.65,.22,.05,silver,'z',10);
 box(p,-5,1,1,2.8,2.8,.75,dark);
 for(let n=0;n<3;n++){
  box(p,3.4+n*1.3,1,1,.76,2.2,.65,silver);
  box(p,3.4+n*1.3,1,1.3,.7,1.32,.3,chip);
 }
 stamp(p,0,-2.66,.86,9,2.1,'BMI160','#ffffff',99);
 const col=pin[0]==='A'?signalA:signalB;
 for(const [j,m] of [wireR,wireB,col,white].entries()){
  const xx=(-3+j)*2.07;
  const sy=j<2?1:-1;
  const vx=sy>0?xx:xx+2;
  tube(p,[[vx,5.05*sy,1],[vx,6.7*sy,1],[vx-1,(7+j*.3)*sy,-.7],[vx-3,(10+2*(j%2))*sy,-3.5]],.38,m);
 }
 return p;
}
function agent(g,index){
 return xiao(component(polar(g,(index*60+30)*rad,R,2.5),'agent'+index));
}
function xiao(p,onFrame=false){
 soft(p,0,0,0,21,17.6,1.6,.77,chip);
 for(const side of [-1,1]){
  for(let i=0;i<7;i++){
   const xx=2.55*(i-3);
   box(p,xx,side*7.9,.9,1.58,1.8,.35,gold);
   cyl(p,xx,side*8.2,1.12,.49,.38,silver,'z',8);
  }
 }
 box(p,-1,0,2.3,10.8,12,3,silver);
 stamp(p,-1,1,3.85,10,3,'ESP32-S3','#1e2834',91);
 stamp(p,-1,-1.6,3.85,9.4,2,'XIAO','#263c48',100);
 soft(p,-9,0,2.36,5.6,8.7,3.6,.9,silver);
 box(p,-11.86,0,2.36,.36,6,1.4,chip);
 for(let y=-4;y<=4;y+=4){box(p,6.9,y,1.46,3.5,2,.8,satin);box(p,6.9,y,1.88,2.29,1.66,.65,dark)}
 cyl(p,8,-4.6,2.5,1.3,2,gold,'z',12);
 if(onFrame)tube(p,[[8,-4.6,3],[11,-6,4],[13,-1,4],[12,11,2],[17,19,1],[12,23,-4]],.58,black);
 else tube(p,[[8,-4.6,3],[9,-6,4],[11,-11,1],[4,-15,-1],[0,-21,-7]],.58,black);
 diode(p,8.9,5.4,1.65,false,.7);
 return p;
}
function bus(g){
 component(g,'bus');
 const boards=[];
 for(let i=0;i<24;i++)boards.push(sensor(g,i,cells[i>>2].pins[i%4]));
 const esp=[];
 for(let i=0;i<6;i++)esp.push(agent(g,i));
 for(const [i,m] of [wireR,wireB,signalA,signalB].entries()){
  hoop(g,0,0,-.75,i<2?R+10+i*2.05:R-10-(i-2)*1.9,i<2?.97:.76,m,160);
 }
 for(const k of [1,4]){
  const t=component(polar(g,k*PI/3,R,-1),'cap');
  cyl(t,0,0,0,4.4,13,black,'x',20);
  cyl(t,6.6,0,0,4.34,.5,silver,'x',20);
  box(t,0,0,4.27,11,1.7,.26,white);
  for(const n of [-1,1])tube(t,[[-6,2*n,0],[-11,n*5,0],[-12,10+n,0]],.46,n>0?wireR:wireB);
 }
 batch(g);return {boards,esp};
}
// The winding sits on the corrugated conduit.  A sector is removed by
// shortening the index range. Inside and outside are real 3D surfaces.
const ridges=tex(64,32,(ctx,w,h)=>{
 for(let x=0;x<w;x++){
  const a=Math.sin(PI*x/w),v=Math.round(55+198*Math.pow(Math.abs(a),.25));
  ctx.fillStyle='rgb('+v+','+v+','+v+')';ctx.fillRect(x,0,1,h);
 }
});ridges.repeat.set(1096,1);
const copper=mat(0xe45821,.78,.285,{map:ridges,bumpMap:ridges,bumpScale:.23,side:T.DoubleSide});
const rubber=mat(0x24333d,.18,.57,{side:T.DoubleSide});
const liner=mat(0x151d27,.05,.81,{side:T.DoubleSide});
function sleeve(g,begin,end,r,count,m,groove=false){
 const shape=geo(['skin',begin,end,r,count].join(':'),()=>{
  const v=[],uv=[],idx=[];
  const slices=32;
  for(let i=0;i<=count;i++){
   const a=i*tau/count+PI/6;
   const rr=r+(groove?.8*Math.cos(a*204):0);
   for(let j=0;j<=slices;j++){
    const b=begin+(end-begin)*j/slices;
    const d=R+rr*Math.cos(b);
    v.push(d*Math.sin(a),d*Math.cos(a),rr*Math.sin(b));
    uv.push(i/count+.013*j/slices,j/slices);
    if(!i||!j)continue;
    const k=i*(slices+1)+j;
    idx.push(k-slices-2,k-slices-1,k,k-slices-2,k,k-1);
   }
  }
  const geo=new T.BufferGeometry();
  geo.setIndex(idx);
  geo.setAttribute('position',new T.Float32BufferAttribute(v,3));
  geo.setAttribute('uv',new T.Float32BufferAttribute(uv,2));
  geo.computeVertexNormals();return geo;
 });
 // draw ranges differ on either wheel
 const o=put(g,shape.clone(),m,0,0,0);o.castShadow=false;
 o.userData.reveal=f=>{
  const i=Math.round(Math.min(1,Math.max(0,f))*count*.5);
  o.geometry.setDrawRange(i*32*6,(count-2*i)*32*6);o.visible=i<count*.5;
 };
 return o;
}
function wheel(side,full){
 const base=group(scene,side*GAP/2,H,0);
 base.rotation.y=-side*PI/2;
 const num=side<0?1:2;
 component(base,'wheel'+num);
 const frame=motor(base,num);
 const rotor=component(group(base),'coupler');
 for(const offset of [-130,-146]) {
   box(rotor,0,11.4,offset,3,.5,6,black);
   box(rotor,0,-11.4,offset,3,.5,6,gold);
 }
 for(let i=0;i<4;i++)box(polar(rotor,i*PI/2,10.95,-138),0,0,0,4,1.5,6.5,dark);
 const disc=component(group(rotor),'wheel'+num);
 cyl(disc,0,0,0,150,6,plate,'z',144);
 hoop(disc,0,0,2.2,149.3,.96,silver,160);
 for(const side of [-1,1]){
  for(const r of [33,112,143])hoop(disc,0,0,3.06*side,r,.28,satin,96);
  cyl(disc,0,0,4*side,26,5,satin,'z',64);
  cyl(disc,0,0,10*side,18,11,silver,'z',48);
  cyl(disc,0,0,15.8*side,9,3,dark,'z',36);
  cyl(disc,0,0,18*side,6,4,gold,'z',6);
  cyl(disc,0,0,19*side,4,4,silver,'z',28);
 }
 for(let k=0;k<6;k++){
  const a=k*PI/3;
  const hub=polar(disc,a,22,7);screw(hub,0,0,0,2.6);
  const clip=component(polar(disc,a,145,5),'mount');
  soft(clip,0,0,0,16,19,5,2,white);screw(clip,0,-5,3.2,2.1);
  box(clip,0,10,-5,16,19,5,ivory);
  for(const n of [-1,1])screw(polar(disc,a+n*.033,136,3),0,0,1,1.7);
 }
 const electricStart=disc.children.length;
 rimElectronics(disc);
 tagSince(disc,electricStart,'power');
 batch(disc);
 const layers=component(group(rotor,0,0,14),'conduit');
 const shell=component(sleeve(layers,-PI,PI,18.53,384,copper),'coil');
 const skin=sleeve(layers,0,PI,16.72,1632,rubber,true);
 const back=sleeve(layers,PI,tau,16.72,1632,rubber,true);
 const inside=sleeve(layers,PI,tau,14.45,256,liner);
 const clips=[];
 for(let i=0;i<6;i++){
  const q=component(polar(layers,i*PI/3,R,0),'mount');
  cyl(q,0,0,0,19.8,8,white,'x',44);
  const lid=soft(q,0,-1,19.3,10,8,3,1,ivory);
  lid.position.y=-1;
  clips.push(q);
 }
 const contents=group(layers), details=full?bus(contents):null;
 function reveal(coil,cut){
  shell.userData.reveal(coil);
  skin.userData.reveal(cut);skin.visible=skin.visible&&coil>0;
  back.visible=inside.visible=coil>0;
  contents.visible=cut>0;
  clips.forEach((clip,k)=>{
   const t=k*PI/3-PI/6;
   clip.visible=Math.abs(Math.atan2(Math.sin(t),Math.cos(t)))>cut*PI;
  });
 }
 reveal(0,0);
 return {base,frame,rotor,disc,layers,details,contents,reveal};
}
const left=wheel(-1,true), right=wheel(1,false);
function signedPow(n,e){return Math.sign(n)*Math.pow(Math.abs(n),e)}
function pillow(g){
 function fabricPoint(u,v){
  const x=signedPow(Math.cos(u),.36),z=signedPow(Math.sin(u),.36),e=Math.pow(Math.max(0,Math.cos(v)),.67);
  const crinkle=3.8*Math.cos(19*u+v*4)*Math.pow(e,5);
  return [e*x*(171+crinkle),51+signedPow(Math.sin(v),.84)*49-e*e*(1-x*x*z*z)*8+crinkle*.48,e*z*(166+crinkle)];
 }
 const pos=[],indices=[],uv=[];
 for(let i=0;i<=120;i++)for(let j=0;j<=28;j++){
  const u=i*tau/120,v=PI*(j/28-.5);
  pos.push(...fabricPoint(u,v));uv.push(i/120,j/28);
  if(i&&j){let k=29*i+j;indices.push(k-30,k-29,k,k-30,k,k-1)}
 }
 const geo=new T.BufferGeometry();geo.setIndex(indices);
 geo.setAttribute('position',new T.Float32BufferAttribute(pos,3));
 geo.setAttribute('uv',new T.Float32BufferAttribute(uv,2));
 geo.computeVertexNormals();cloth.side=T.DoubleSide;
 put(g,geo,cloth,0,0,0);
 tube(g,Array.from({length:120},(_,k)=>fabricPoint(tau*k/120,0)),2.1,mat(0x764420,0,.97),true,190);
}
const fixed=component(group(scene),'support');const pad=group(fixed);pad.rotation.y=-.60;
pillow(pad);shade(fixed,0,.35,0,580,550,.75,true);
cyl(fixed,0,192,0,62,195,foam,'y',72);
for(let k=0;k<3;k++)cyl(fixed,0,100+93*k,0,62.5,4,ivory,'y',80);
const roll=group(fixed,0,334,0);
cyl(roll,0,0,0,53.5,144,foam,'z',80);
for(const side of [-1,1]){
 cyl(roll,0,0,72*side,50.5,1,ivory,'z',80);
 for(const r of [19,26,35,43,48])hoop(roll,0,0,72.5*side,r,.39,white);
 cyl(roll,0,0,73*side,17,.9,cloth,'z',48);cyl(roll,0,0,73.55*side,14,.45,satin,'z',48);
}
soft(roll,0,50,0,60,7,95,3.2,ivory);
const witness=component(group(fixed,0,H,0),'witness');witness.rotation.x=-PI/2;
soft(witness,0,0,0,34,45,2.8,1,red);
for(const s of [-1,1])for(let i=0;i<7;i++){
 const x=13*s,y=-14+i*4.4;
 cyl(witness,x,y,1.7,1.4,.6,gold,'z',12);cyl(witness,x,y,2,.73,.8,black,'z',12);
}
box(witness,0,2,2.45,10.5,10.5,3,chip);
box(witness,0,2,4.1,8.7,8.7,.68,silver);
stamp(witness,0,-10.6,1.6,20,5.4,'ADXL355','#ffffff',92);
for(let k=0;k<4;k++)box(witness,-6+k*4,11,1.9,2.3,3,.9,silver);
diode(witness,9,15,3,true);
box(witness,0,20,3,12,6,5,black);
const power=component(group(fixed,-29,110,-106),'usb');power.rotation.y=.21;
soft(power,0,0,0,95,25,51,6,black);
for(let k=0;k<4;k++)box(power,-25+k*4,12.7,0,2,.6,2,ledG);
component(tube(fixed,[[0,393,-20],[0,397,-52],[5,382,-91],[19,283,-103],[27,200,-106],[19,129,-119],[14,111,-115]],2.2,black),'usb');
const stations=component(group(scene),'stations');
const halo=mat(0x4fdfc5,.3,.35,{transparent:true,opacity:.65});
for(let k=0;k<4;k++){
 const a=k*PI/2,p=group(stations,0,H+Math.cos(a)*163,Math.sin(a)*163);
 hoop(p,0,0,0,17,1.2,halo,42).rotation.y=PI/2;
 soft(p,0,0,0,4,13,16,1,halo);
}
stations.visible=false;
const wedge=component(group(left.base,0,0,38),'window');
const jaw=arcMaterial(0x41fed2,.19);
function arcMaterial(color,opacity){return basic(color,{transparent:true,opacity,depthWrite:false,side:T.DoubleSide})}
const fan=put(wedge,new T.RingGeometry(113,200,58,1,PI/2-9*rad,18*rad),jaw,0,0,0);
const edgeMat=arcMaterial(0x66ffdb,.97);
for(const v of [-9,9])box(polar(wedge,v*rad,156,0),0,0,0,1.25,88,.5,edgeMat);
put(wedge,new T.RingGeometry(198.7,200,44,1,PI/2-9*rad,18*rad),edgeMat,0,0,.5);
const cutLight=new T.PointLight(0xffeadd,1.6,680,0);
cutLight.position.set(90,694,120);scene.add(cutLight);
const marks=[];
for(let n=0;n<24;n++){
 const h=component(polar(left.rotor,(n+.5)*PI/12,R,33),'sensor'+(n+1));
 const m=arcMaterial(0x76ffe2,1);
 hoop(h,0,0,0,12,1,m,40);
 marks.push(h);
}
function tickWindow(enable,angle) {
 wedge.visible=enable;
 marks.forEach((o,i)=>{o.visible=enable && Math.cos(angle-(i+.5)*PI/12)>Math.cos(9*rad)});
}
