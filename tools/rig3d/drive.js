// Illustrative placement on the stationary front post. Coordinates are in mm.
// Order is by physical wheel, not by bridge number.
const bridgeOrder=swappedBridges?['B','A']:['A','B'];
const bridgePins=b=>b==='A'?'D0/D1':'D2/D3';
const drivePanel=component(group(scene,322,206,235),'mot');
const driveLamps=[],driveLeads=group(scene);
function motorBoard(){
 const g=drivePanel;
 const faceplate=mat(0x1d3548,.36,.46);
 const turquoise=mat(0x22988c,.29,.31);
 const a=mat(0x92efd9,.22,.4),b=mat(0xf3ad6b,.18,.4);
 // Bracket and mounting plate.
 soft(g,-30,0,-7,28,74,10,2,dark);
 soft(g,0,0,-1,182,106,4,1.8,satin);
 soft(g,0,0,1,179,103,3,1.4,faceplate);
 for(const sx of [-1,1])for(const sy of [-1,1])screw(g,84*sx,46*sy,3,2.6);
 // Separate 5 V rail and the small control board.
 converter(g,0,-26,false,'5.00');
 soft(g,0,19,6,36,31,2,.85,olive);
 for(const sx of [-1,1])for(const sy of [-1,1])screw(g,15*sx,19+sy*12,8,1.38);
 xiao(group(g,0,19,10),true);
 soft(g,0,42,4,31,6,2,.8,black);
 for(let k=0;k<3;k++)box(g,-10+3*k,42,5.1,.8,3.2,.2,satin);
 stamp(g,0,0,3,23,4.1,'PWM 20 kHz','#cfdee5',100);
 const feedStart=g.children.length;
 // Bulk capacitor, barrel socket and incoming cable.
 cyl(g,41,-28,14,6.3,20,black);
 cyl(g,41,-28,24.2,5.9,.6,silver);
 for(const s of [-1,1])box(g,41,-28,24.6,8,.36,.12,dark).rotation.z=s*.78;
 soft(g,67,-31,7,22,13,10,1.5,black);
 cyl(g,82,-31,8,5,10,silver,'x');
 cyl(g,92,-31,8,5.6,15,opaqueRubber,'x');
 stamp(g,67,-18,3,20,6,'12 V','#ffddbf',110);
 tube(g,[[99,-31,8],[113,-34,8],[121,-61,1],[125,-112,-10],[148,-198,-16],[204,-203,-25],[297,-203,-81],[425,-203,-119]],2.6,black);
 for(const n of [-1,1]){
  const col=n>0?wireR:wireB;
  tube(g,[[59,-31+n*2,9],[50,-36+n*2,7],[40,-39+n*2,6],[26,-36+n*2,10],[18+n*2,-33,15]],.91,col);
  tube(g,[[-18+n*2,-33,15],[-29+n*1.6,-33,12],[-32+n*1.6,-16,7],[-23+n*2,3,7],[-10+n*2,6,6]],.74,col);
 }
 tagSince(g,feedStart,'input12');
 // Each output gets its own driver, screw terminals and signal pair.
 for(const i of [0,1]){
  const s=i?1:-1,x=56*s,c=i?b:a,tint=i?'#ffbf88':'#97f6de';
  const bridge=bridgeOrder[i];
  const first=g.children.length;
  const d=group(g,x,10,7);
  soft(d,0,0,0,46,30,2,.85,blue);
  for(const sx of [-1,1])for(const sy of [-1,1]){
   cyl(d,20*sx,sy*12,-2.4,1.5,4.7,gold);
   screw(d,20*sx,sy*12,1.7,1.28);
  }
  soft(d,0,0,2,19,18,3,.7,chip);
  box(d,0,0,4,20,17,2,dark);
  for(let k=-3;k<=3;k++)box(d,k*2.8,0,7.3,1.3,17,6,satin);
  for(const k of [-1,1]){
   soft(d,k*16,0,4.6,8,17,7.5,.6,turquoise);
   for(const j of [-1,1]){
    cyl(d,k*16,4*j,8.6,2.2,.85,silver);
    box(d,k*16,4*j,9.1,3.5,.46,.23,dark).rotation.z=.76;
   }
  }
  stamp(d,0,-11.9,1.2,24,4.7,'DRV8871','#edf9f9',105);
  box(g,x,30,3,42,1.2,.6,c);
  stamp(g,x,37,3.5,42,7,'M'+(i+1)+'  /  '+bridge+'  '+bridgePins(bridge),tint,92);
  const live=group(g,x,22,8.75);driveLamps.push(live);
  for(const n of [-1,1]){
   cyl(g,s*15,20+2.2*n,8,1.25,1.8,gold);
   tube(g,[[s*15,20+2.2*n,8],[s*20,20+2.2*n,10],[s*30,15+n*3,12],[s*35,10+4*n,12],[s*40,10+4*n,12]],.71,n>0?c:ivory);
   const feed=[[x+6*n,-3,9],[x+6*n,-11+n,8]];
   if(i===0)feed.push([-44,-26+n*2,6],[-28,-43+n*2,5],[0,-46+n*2,5],[29,-45+n*2,5],[50,-41+n*2,6]);
   else feed.push([65+n*3,-18,5]);
   tube(g,[...feed,[63,-33+n*2,7]],.8,n>0?wireR:wireB);
  }
  tagSince(g,first,'bridge'+(i+1));
 }
 // Route each cable pair from the outer motor to its own output terminals.
 for(let i=0;i<2;i++){
  const s=i?1:-1;
  for(const n of [-1,1]){
   const col=n>0?wireR:wireB;
   const route=[[s*477,390,n*8],[s*492,390,n*9],[s*492,362,19+n*2],[s*458,331,34+n*2],
    [s*370,316,38+n*2],[s*320,311,59+n*2],[s*316,309,155+n*2],[s*315,304,207+n*2]];
   if(i){
    route.push([349,285,218+n*2],[400,276,224+n*2],[420,243+n*3,235],[411,216+n*4,247],[394,216+n*4,247]);
   }else{
    route.push([-313,232,214+n*2],[-313,113,215+n*2],[-296,12,226+n*2],[-252,3,236+n*2],
     [-135,2.5,246+n*2],[44,2.5,251+n*2],[158,3,252+n*2],[217,20,252+n*2],[222,144,242+n*2],
     [224,197+n*4,245],[235,216+n*4,247],[250,216+n*4,247]);
   }
   component(tube(driveLeads,route,1.32,col,false,100),'motor'+(i+1));
  }
 }
 batch(g);
 for(const lamp of driveLamps)diode(lamp,0,0,0,true,1.2);
}
motorBoard();
const driveLight=new T.PointLight(0xe1f8ff,0,540,0);
driveLight.position.set(379,311,460);scene.add(driveLight);
function showDrive(visible,close,run1,run2){
 drivePanel.visible=driveLeads.visible=visible;
 driveLamps[0].visible=run1;driveLamps[1].visible=run2;
 driveLight.intensity=close?1.15:0;
}
