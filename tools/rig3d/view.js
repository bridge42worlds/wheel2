const smooth=v=>Math.max(0,Math.min(1,v))**2*(3-2*Math.max(0,Math.min(1,v)));
const mix=(a,b,f)=>a+(b-a)*f;
const lerp=(a,b,f)=>a.map((v,k)=>mix(v,b[k],f));
const sequence=[0,1,8,2,3,4,5,6,7];
const timeCuts=[0,5,9.5,14.5,18.5,23,27,32,36.5,41];
const shots=[
 // Camera from, camera to, target from, target to, field of view
 [[901,733,1235],[490,633,1425],[0,264,0],[0,268,0],37],
 [[640,505,332],[508,492,336],[356,H-22,4],[351,H-18,2],33],
 [[102,693,433],[-61,660,369],[0,310,0],[0,350,0],36],
 [[430,549,261],[498,487,40],[-225,H-14,0],[-225,H-14,0],39],
 [[498,487,40],[349,537,68],[-225,H-14,0],[-225,H+30,0],39],
 [[76,682,48],[56,618,-32],[-211,537,0],[-211,538,0],25],
 [[285,615,32],[235,579,-23],[-210,H+97,0],[-212,H+97,0],32],
 [[-695,566,1340],[755,807,1360],[0,260,0],[0,256,0],37],
 [[433,269,571],[273,235,515],[322,197,240],[322,200,241],31]
];
const part=[0,1,2,3,4,5,6,0,7];
function stage(k,f){
 const key=shots[k],u=f*.62+.38*smooth(f);
 const pos=lerp(key[0],key[1],u),target=lerp(key[2],key[3],u);
 let coil=0,cut=0;
 if(k===4){coil=smooth(f*2.8);cut=.44*smooth((f-.29)*2.25)}
 if(k===5){coil=1;cut=.44}
 if(k===6){coil=1;cut=1}
 return {pos,target,fov:key[4],cut,coil,k,view:part[k]};
}
const overlay=document.querySelector('#overlay');
const composite=document.createElement('canvas');
let W,Hpx;
function resize(w,h){
 W=w;Hpx=h;renderer.setSize(w,h,false);overlay.width=composite.width=w;overlay.height=composite.height=h;
 camera.aspect=w/h;camera.updateProjectionMatrix();
}
function renderView(p,angle,secondAngle=angle,running=[true,true]){
 const {pos,target,fov,coil,cut,view}=p;
 camera.fov=fov;camera.position.set(...pos);camera.lookAt(...target);camera.updateProjectionMatrix();
 left.rotor.rotation.z=angle;right.rotor.rotation.z=-secondAngle+.26;
 const full=view<=2||view===7;
 right.base.visible=fixed.visible=left.frame.visible=full;
 showDrive(full,view===7&&!p.wide,running[0],running[1]);
 left.reveal(coil,cut);
 tickWindow(view===6,angle);
 cutLight.intensity=view===5?1.45:view===4||view===6?.95:0;
 renderer.render(scene,camera);
}
function shotFrame(time){
 const n=sequence.findIndex((_,i)=>time<timeCuts[i+1]);
 const slot=n<0?sequence.length-1:n,k=sequence[slot],local=time-timeCuts[slot];
 const f=local/(timeCuts[slot+1]-timeCuts[slot]);
 const p=stage(k,f);p.slot=slot;
 const angle=k===0?time*.74+.33:k===1?local*.48+.33:k===2?local*.28:k===3?PI/6-1.1*(1-smooth(f)):k===6?PI/6+local*14*rad:k===7?local*.73+.2:PI/6;
 renderView(p,angle);
 const ctx=composite.getContext('2d');
 ctx.fillStyle='#112334';ctx.fillRect(0,0,W,Hpx);ctx.drawImage(renderer.domElement,0,0);
 if(typeof captions==='function')captions(ctx,p,time,f);
 return composite;
}
if(filming){document.body.className='film';resize(1152,648);}
window.showFrame=(t,q=.95)=>shotFrame(t).toDataURL('image/jpeg',q).slice(23);
window.resizeRig=resize;
const mint='#8cf4d9',golden='#ffb178',ink='#10202f',paper='#f8fbfc';
const stories=[
 ['Два колеса и неподвижный датчик','В модели между дисками 45 см. У каждого колеса свой привод.'],
 ['Привод с внешней стороны','Вал Ø8 мм проходит через две опоры. Мотор передаёт вращение через муфту.'],
 ['Свидетель №8','ADXL355 расположен между колёсами на отдельной мягкой опоре.'],
 ['Диск первого колеса','Аккумуляторы и преобразователи вращаются вместе с диском. Чёрные планки — антенны.'],
 ['Что внутри обода','Под медной обмоткой проходит разрезная гофра Ø35 мм. В ней уложены шесть ячеек.'],
 ['Ячейка №'+cells[0].id,'Четыре соседних BMI160 подключены к одной ESP32-S3. От питания: '+cells[0].pins.join(' → ')+'.'],
 ['Проход через верхнюю точку','Шаг датчиков 15°. Окна шириной 18° перекрываются на 3° при равномерной укладке.'],
 ['Первое колесо — 24 датчика','Второе колесо показано условно. Фактическую раскладку определим после сборки.'],
 ['Агент моторов №10','Одна плата на раме управляет двумя мостами DRV8871. У каждого мотора свой канал ШИМ.']
];
function project(obj,coords) {
 const q=V(...coords).applyMatrix4(obj.matrixWorld).project(camera);
 return [(1+q.x)*W/2,(1-q.y)*Hpx/2,q.z];
}
function rounded(ctx,x,y,w,h,r){
 ctx.beginPath();ctx.roundRect(x,y,w,h,r);ctx.closePath();
}
const face=(w,s)=>w+' '+s+'px "Segoe UI", Arial, sans-serif';
let selectedCell=0,layerValue=144,focusKey=null;
function lineTags(ctx,view,k,fade,interactive=false){
 if(fade<.02)return;
 const scale=interactive?Math.min(W/1120,Hpx/640):W/1600;
 const smallView=interactive&&innerWidth<680;
 const size=interactive?Math.max((smallView?11:13)*Math.min(2,devicePixelRatio),scale*17):23*scale;
 ctx.save();ctx.globalAlpha=fade;ctx.font=face(600,size);
 ctx.lineJoin='round';ctx.textBaseline='middle';
 const locator=(g,xyz)=>{const q=project(g,xyz);if(interactive)q.part=partOf(g);return q};
 const rotor=(x,y,z)=>locator(left.rotor,[x,y,z]);
 const fixedPoint=(x,y,z)=>locator(fixed,[x,y,z]);
 const drive=(x,y,z)=>locator(right.frame,[x,y,z]);
 const taken=[];
 function tag(q,x,y,name,col=mint,key=q?.part){
  if(!q||q[2]>1||q[2]<-1||q[0]<0||q[0]>W||q[1]<0||q[1]>Hpx)return;
  const h=size*1.96,w=ctx.measureText(name).width+size*1.42;
  const tx=Math.max(w/2+size*.45,Math.min(W-w/2-size*.45,W*x)),ty=y*Hpx;
  const dx=tx-q[0],dy=ty-q[1];
  const side=Math.abs(dx)>Math.abs(dy)*.83;
  const bx=side?tx-Math.sign(dx)*w/2:tx;
  const by=side?ty:ty-Math.sign(dy)*h/2;
  if(interactive&&taken.some(([a,b,c])=>Math.abs(a-tx)<(c+w)/2+size*.3&&Math.abs(b-ty)<1.15*h))return;
  taken.push([tx,ty,w]);
  if(interactive&&key===focusKey){
   ctx.save();
   const r=size*1.58;
   ctx.beginPath();ctx.arc(q[0],q[1],r,0,tau);
   ctx.fillStyle='#83f7d926';ctx.fill();ctx.lineWidth=size*.18;ctx.strokeStyle=mint;ctx.stroke();
   ctx.restore();
  }
  if(interactive)tagAreas.push({key,x:tx,y:ty,w,h});
  ctx.save();
  ctx.shadowColor='#0009';ctx.shadowBlur=3*scale;
  ctx.beginPath();ctx.moveTo(q[0],q[1]);
  if(side)ctx.lineTo(bx-Math.sign(dx)*Math.min(38*scale,Math.abs(dx)*.25),by);
  ctx.lineTo(bx,by);ctx.strokeStyle=col;ctx.lineWidth=Math.max(1.2,1.8*scale);ctx.stroke();
  ctx.fillStyle=col;ctx.beginPath();ctx.arc(q[0],q[1],size*.2,0,tau);ctx.fill();
  ctx.lineWidth=Math.max(.8,scale);ctx.beginPath();ctx.arc(q[0],q[1],size*.39,0,tau);ctx.stroke();
  ctx.shadowBlur=0;
  rounded(ctx,tx-w/2,ty-h/2,w,h,size*.38);ctx.fillStyle='rgba(9,24,37,.92)';ctx.fill();
  ctx.strokeStyle=col+'72';ctx.lineWidth=.9*scale;ctx.stroke();
  ctx.fillStyle=paper;ctx.textAlign='center';ctx.fillText(name,tx,ty-size*.04);ctx.restore();
 }
 const yTop=smallView?.25:interactive?.20:.155;
 if(view===0){
  if(k===7||stations.visible){
   tag(fixedPoint(0,H+3,0),.49,yTop,'№8  ·  Статика',mint,'witness');
   if(stations.visible)tag(locator(stations,[0,H+163,0]),.22,.35,'План · 4 точки',golden);
  }else{
   tag(locator(left.base,[0,161,14]),.18,.225,'Колесо 1');
   tag(locator(right.base,[0,161,14]),.82,.225,'Колесо 2',golden);
   if(!smallView)tag(fixedPoint(0,H+3,0),.5,.135,'№8',mint,'witness');
   tag(locator(drivePanel,[0,19,14]),.847,smallView?.66:.61,'Моторы · №10',golden);
  }
 }else if(view===1){
  tag(drive(0,7,-207),.84,.24,'Мотор-редуктор',golden,'motor2');
  tag(drive(0,8,-138),.52,smallView?.36:.18,'Муфта',mint,'coupler');
  tag(drive(0,1,-65),.18,.58,'Вал и опоры',mint,'shaft');
 }else if(view===2){
  tag(locator(witness,[0,0,4]),.7,.23,'ADXL355');
  tag(fixedPoint(0,300,45),.265,.63,'Мягкая опора',golden);
 }else if(view===3){
  tag(rotor(-61,15,28),.16,.43,'2 × 18650',mint,'battery');
  tag(rotor(0,86,22),.21,yTop,'DC-DC',mint,'dc');
  tag(rotor(127,0,11),.83,.53,'Антенна',mint,'aerial');
  tag(rotor(75,147,31),.825,yTop,'Медная обмотка',golden,'coil');
 }else if(view===4){
  if(!interactive||layerValue>70&&layerValue<172)tag(rotor(82,-143,30),.83,.64,'Гофра',golden,'conduit');
  else if(layerValue<=70)tag(rotor(82,-143,30),.83,.64,'Обмотка',golden,'coil');
  if(interactive?layerValue>117:k===4&&movieT>25){
   tag(locator(left.details.esp[0],[0,0,3]),.24,yTop,'Агент №'+cells[0].id);
   tag(locator(left.details.boards[3],[0,0,2]),.82,.27,'BMI160');
  }
 }else if(view===5){
  tag(locator(left.details.esp[selectedCell],[0,0,3]),.5,smallView?.24:interactive?.175:.126,'XIAO ESP32-S3',golden);
  for(let i=0;i<4;i++){
   const ch=cells[selectedCell].pins[i];
   tag(locator(left.details.boards[selectedCell*4+i],[0,0,2]),[.117,.28,.72,.88][i],smallView?[.63,.57,.57,.63][i]:[.615,.56,.56,.615][i],
    (selectedCell*4+i+1)+'  ·  '+ch,ch[0]==='A'?mint:'#cbb2ff');
  }
 }else if(view===6){
  tag(locator(wedge,[0,187,0]),.26,.22,'Окно ±9°');
  tag(locator(wedge,[26,165,-17]),.79,.24,'24 датчика',golden,'wheel1');
 }else if(view===7){
  const panel=(x,y,z)=>locator(drivePanel,[x,y,z]);
  tag(panel(0,19,15),.5,smallView?.26:interactive?.17:.101,'ESP32-S3 · №10');
  for(const i of [0,1]){
   const b=bridgeOrder[i],name='Мост '+b+' → М'+(i+1);
   tag(panel(i?56:-56,10,17),smallView?(i?.765:.18):(i?.875:.125),smallView?.346:.326,name,i?golden:mint,'bridge'+(i+1));
  }
  tag(panel(0,-26,20),.16,smallView?.62:.666,'DC-DC · 5 В',mint,'step5');
  tag(panel(76,-31,12),.867,smallView?.62:.657,'Вход 12 В',golden,'input12');
 }
 ctx.restore();
}
let movieT=0;
function captions(ctx,p,t,f){
 movieT=t;
 const k=p.k,slot=p.slot,local=t-timeCuts[slot],remaining=timeCuts[slot+1]-t;
 ctx.save();ctx.scale(W/1600,Hpx/900);
 const gradient=(y,to,a,b)=>{
  const g=ctx.createLinearGradient(0,y,0,to);g.addColorStop(0,a);g.addColorStop(1,b);
  ctx.fillStyle=g;ctx.fillRect(0,Math.min(y,to),1600,Math.abs(to-y));
 };
 gradient(0,205,'rgba(4,15,27,.64)','rgba(4,15,27,0)');
 gradient(900,595,'rgba(4,15,25,.98)','rgba(4,15,25,0)');
 const vignette=ctx.createRadialGradient(800,398,265,800,420,960);
 vignette.addColorStop(0,'rgba(3,14,25,0)');vignette.addColorStop(1,'rgba(3,14,25,.4)');
 ctx.fillStyle=vignette;ctx.fillRect(0,0,1600,900);
 ctx.fillStyle=mint;ctx.fillRect(58,44,34,4);
 ctx.textBaseline='middle';ctx.font=face(650,19);ctx.fillText('КОЛЕСО   /   ФАЗА 03',107,46);
 ctx.textAlign='right';ctx.fillStyle='#d8e6ef';ctx.font=face(550,19);ctx.fillText('3D-МОДЕЛЬ     •     0'+(slot+1)+' / 09',1540,46);
 ctx.textAlign='left';
 const visible=smooth(local/.45)*smooth(remaining/.36);
 ctx.globalAlpha=visible;
 ctx.fillStyle=paper;ctx.font=face(600,47);ctx.fillText(stories[k][0],58,761+12*(1-visible));
 ctx.fillStyle='#d4e2e9';ctx.font=face(400,25);ctx.fillText(stories[k][1],60,820+12*(1-visible),1470);
 ctx.globalAlpha=1;
 for(let i=0;i<sequence.length;i++){
  const span=1486/sequence.length,x=60+i*span,w=span-9;ctx.fillStyle='#ffffff35';ctx.fillRect(x,863,w,3);
  ctx.fillStyle=mint;ctx.fillRect(x,863,w*(i<slot?1:i>slot?0:f),3);
 }
 ctx.restore();
 lineTags(ctx,p.view,k,smooth((local-.32)/.43)*smooth((remaining-.22)/.42));
 const fade=1-smooth(Math.min(k===0?1:local/.16,remaining/(k===7?.48:.16)));
 if(fade>0){ctx.fillStyle='rgba(8,21,34,'+fade+')';ctx.fillRect(0,0,W,Hpx)}
}

if(!filming){
 const el=id=>document.getElementById(id),canvas=renderer.domElement,ctx=overlay.getContext('2d');
 const target=V(),orbit=new T.Spherical(),presets=[...document.querySelectorAll('[data-p]')].sort((a,b)=>Number(a.dataset.p)-Number(b.dataset.p));
 const hints=['Два колеса и свидетель №8','Мотор, муфта и опоры','Статика · ADXL355','Диск первого колеса','Устройство обода','Ячейки','Верхнее окно · 18°','Агент моторов №10'];
 const cellRow=el('cellRow'),peel=el('peel');
 const cellKeys=cells.map(({id},i)=>{
  const b=document.createElement('button');b.textContent='№'+id;
  b.title='Ячейка '+(i+1)+' от начала шины';
  b.onclick=()=>{selectedCell=i;select(5)};cellRow.appendChild(b);return b;
 });
 let p,angle=PI/6,spin=false,labels=true,showStations=false,dirty=true,last=0;
 let initialFov,shifting=false,secondAngle=angle;
 const motors=[0,1].map(i=>{
  el('m'+(i+1)).textContent='М'+(i+1)+' · '+bridgeOrder[i];
  const slider=el('rpm'+(i+1)),out=el('v'+(i+1));
  const motor={slider,out,speed:0,hold:0};
  slider.oninput=()=>ui();
  return motor;
 });
 function showSpeed(m){
  const goal=Number(m.slider.value);
  const text=(goal<0?'−':goal>0?'+':'')+Math.abs(goal)+' об/мин';
  if(m.out.textContent!==text)m.out.textContent=text;
 }
 // A visual ramp only. Reverse through zero, then hold for one second.
 function advance(m,dt){
  const goal=Number(m.slider.value);
  const reversing=goal*m.speed<0;
  const desired=reversing||m.hold>0?0:goal;
  if(m.hold>0)m.hold=Math.max(0,m.hold-dt);
  const previous=m.speed;
  m.speed+=Math.sign(desired-previous)*Math.min(90*dt,Math.abs(desired-previous));
  if(previous!==0&&m.speed===0)m.hold=1;
  return (previous+m.speed)*.5*dt*tau/60/(p.view===6?32:12);
 }
 function clearMotion(){
  for(const m of motors){m.speed=0;m.hold=0}
 }
 el('driveView').onclick=()=>{
  if(p.view!==7)return;
  const wasRunning=spin,a=angle,b=secondAngle;
  select(7,!p.wide,true);angle=a;secondAngle=b;spin=wasRunning;ui();
 };
 el('zeroRpm').onclick=()=>{
  spin=false;clearMotion();
  for(const m of motors)m.slider.value=0;
  ui();
 };
 function fit(){
  const ratio=Math.min(2,devicePixelRatio,Math.sqrt(3900000/(innerWidth*innerHeight)));
  resize(Math.round(innerWidth*ratio),Math.round(innerHeight*ratio));
  dirty=true;
 }
 function mark(b,active){
  b.classList.toggle('on',active);b.setAttribute('aria-pressed',String(active));
 }
 function ui(){
  presets.forEach((b,i)=>mark(b,p.view===i));
  mark(el('spin'),spin);mark(el('labels'),labels);mark(el('future'),showStations);
  el('spin').textContent=spin?'Ⅱ Пауза':motors.every(m=>Number(m.slider.value)===0)?'▶ Оба по 74':'▶ Вращать';
  el('spin').title=p.view===5?'Наблюдать за проходом датчиков через окно':'Вращение колёс в замедленном темпе';
  const i=p.view,cell=cells[selectedCell];
  cellRow.hidden=i!==5;el('layers').hidden=i!==4;el('inZone').hidden=i!==6;
  el('motors').hidden=i!==7;
  el('driveView').textContent=p.wide?'К агенту':'К колёсам';
  motors.forEach(showSpeed);
  cellKeys.forEach((b,n)=>mark(b,n===selectedCell));
  el('heading').textContent=i===5?'Ячейка '+(selectedCell+1)+'  ·  Агент №'+cell.id:hints[i];
  const guide=innerWidth<680?'Касание детали — схема · тяните для поворота':'Нажмите на деталь или подпись для схемы · тяните для поворота · колёсико для масштаба';
  el('help').textContent=i===7?(innerWidth<680?'Модель · замедление ×12 · знак меняет направление':'Только 3D-модель · замедление ×12 · знак задаёт направление вращения'):
   i===5?'BMI160   ·   A = '+cell.a+'   ·   B = '+cell.b+'   ·   0x68 / 0x69':
   i===6?'Шаг 15° · перекрытие 3° при равномерной укладке':
   showStations?'Четыре дополнительные точки измерения показаны условно':
   i===4?'Сдвигайте ползунок, чтобы заглянуть внутрь обода':guide;
  stations.visible=showStations;dirty=true;
 }
 function layers(){
  layerValue=Number(peel.value);
  p.coil=Math.min(1,layerValue/100);p.cut=Math.max(0,layerValue/100-1);
  dirty=true;
 }
 const inspector=installInspector(canvas,()=>{spin=false;ui()},key=>{
  const sensor=key.startsWith('sensor'),n=Number(key.slice(sensor?6:5));
  selectedCell=sensor?Math.floor((n-1)/4):n;
  labels=true;select(5);focusKey=key;
 });
 function select(i,wide=false,keep=false){
  inspector.close();inspector.hideHover();focusKey=null;
  if(i!==0&&i!==2)showStations=false;
  if(!keep){spin=false;clearMotion()}
  p=stage(i===7?(wide?0:8):i,i===4?.97:i===3?.86:i===6?.18:.5);
  angle=secondAngle=(i===5?selectedCell*60+30:30)*rad;
  if(i===7){
   p.view=7;p.wide=wide;
   if(wide){p.target=[0,182,0];p.pos=[750,734,1610];p.fov=39}
   else{p.pos=[369,252,572];p.target=[322,187,240];p.fov=35}
  }
  if(i===5)p.cut=1;
  if(i===0){p.target[1]=234;p.fov=39}
  if(i===3){p.target[1]=H-26;p.fov=41}
  if(i===4){peel.value=144;layers();p.pos=[477,H+95,69];p.target=[-225,H-39,0];p.fov=43}
  if(i===2&&showStations){p.target=[0,H,0];p.pos=[160,600,685]}
  target.fromArray(p.target);
  orbit.setFromVector3(V(...p.pos).sub(target));
  initialFov=p.fov;
  ui();
 }
 function toggleSpin(){
  inspector.close();
  if(p.view===5){select(6);angle=secondAngle=(selectedCell*60+30)*rad}
  if(!spin&&motors.every(m=>Number(m.slider.value)===0))for(const m of motors)m.slider.value=74;
  spin=!spin;ui();
 }
 function turn(dx,dy){
  orbit.theta-=dx*.006;
  const limit=(p.view<3||p.view===7)?Math.acos(Math.max(-1,Math.min(1,(8-target.y)/orbit.radius))):PI-.04;
  orbit.phi=Math.max(.04,Math.min(limit,orbit.phi-dy*.006));
  dirty=true;
 }
 function zoom(factor){
  orbit.radius=Math.max(43,Math.min(4400,orbit.radius*factor));
  turn(0,0);
 }
 function pan(dx,dy){
  const k=2*orbit.radius*Math.tan(p.fov*rad*.5)/innerHeight;
  target.addScaledVector(V().setFromMatrixColumn(camera.matrixWorld,0),-dx*k);
  target.addScaledVector(V().setFromMatrixColumn(camera.matrixWorld,1),dy*k);
  target.y=Math.max(p.view<3||p.view===7?18:-200,Math.min(950,target.y));
  turn(0,0);
 }
 const pointers=new Map();
 canvas.addEventListener('pointerdown',e=>{
  if(pointers.size>=2)return;
  canvas.setPointerCapture(e.pointerId);
  pointers.set(e.pointerId,{x:e.clientX,y:e.clientY});
  shifting=e.shiftKey||e.button===2;
 });
 canvas.addEventListener('pointermove',e=>{
  const prev=pointers.get(e.pointerId);if(!prev)return;
  const x=e.clientX,y=e.clientY,dx=x-prev.x,dy=y-prev.y;
  if(pointers.size===2){
   const other=[...pointers.values()].find(v=>v!==prev);
   const d=Math.hypot(x-other.x,y-other.y);
   if(d>12)zoom(Math.hypot(prev.x-other.x,prev.y-other.y)/d);
   pan(dx/2,dy/2);
  }else if(shifting||e.shiftKey)pan(dx,dy);
  else turn(dx,dy);
  pointers.set(e.pointerId,{x,y});
 });
 for(const event of ['pointerup','pointercancel','lostpointercapture']){
  canvas.addEventListener(event,e=>pointers.delete(e.pointerId));
 }
 canvas.addEventListener('contextmenu',e=>e.preventDefault());
 canvas.addEventListener('wheel',e=>{
  e.preventDefault();zoom(Math.exp(Math.max(-.32,Math.min(.32,(e.deltaMode?18:1)*e.deltaY*.00145))));
 },{passive:false});
 canvas.addEventListener('dblclick',()=>select(p.view));
 el('plus').onclick=()=>zoom(.82);el('minus').onclick=()=>zoom(1/.82);
 presets.forEach((b,i)=>b.onclick=()=>select(i));
 el('spin').onclick=toggleSpin;
 el('labels').onclick=()=>{labels=!labels;ui()};
 el('future').onclick=()=>{showStations=!showStations;select(p.view===2?2:0)};
 el('reset').onclick=()=>{labels=true;showStations=false;selectedCell=0;for(const m of motors)m.slider.value=74;select(0)};
 peel.oninput=layers;
 window.addEventListener('resize',()=>{fit();ui()});
 window.addEventListener('keydown',e=>{
  if(e.ctrlKey||e.metaKey||e.altKey||e.target.tagName==='INPUT')return;
  if(e.code==='Space'&&e.target.tagName!=='BUTTON')toggleSpin();
  else if(e.key==='ArrowLeft')turn(22,0);
  else if(e.key==='ArrowRight')turn(-22,0);
  else if(e.key==='ArrowUp')turn(0,19);
  else if(e.key==='ArrowDown')turn(0,-19);
  else if(e.key==='Escape')select(p.view);
  else return;
  e.preventDefault();
 });
 function tick(now){
  if(spin){
   const dt=Math.min(.09,(now-last)/1000);
   angle+=advance(motors[0],dt);secondAngle+=advance(motors[1],dt);
  }
  last=now;
  if(dirty||spin){
   // Keep all six cells within the frame on narrow screens.
   const narrow=Math.max(1,(p.view===5?1.77:p.view===2?1:1.39)/camera.aspect);
   p.fov=2*Math.atan(Math.tan(initialFov*rad*.5)*Math.min(2.5,narrow))/rad;
   const delta=V().setFromSpherical(orbit);
   if(narrow>2.5)delta.multiplyScalar(narrow/2.5);
   p.pos=delta.add(target).toArray();p.target=target.toArray();
   renderView(p,angle,secondAngle,motors.map(m=>spin&&m.speed!==0));
   if(p.view===6){
    const active=marks.flatMap((m,n)=>m.visible?[(n+1)+' (№'+cells[n>>2].id+')']:[]);
    const message=(active.length>1?'Датчики в окне   ':'Датчик в окне   ')+active.join('  и  ');
    if(el('inZone').textContent!==message)el('inZone').textContent=message;
   }
   ctx.clearRect(0,0,W,Hpx);
   tagAreas.length=0;
   if(labels)lineTags(ctx,p.wide?0:p.view,p.wide?0:p.view,1,true);
   dirty=false;
  }
  requestAnimationFrame(tick);
 }
 fit();select(0);requestAnimationFrame(tick);
}
