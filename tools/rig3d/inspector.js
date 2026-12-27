// Inspect actual meshes (including batched PCB instances) and the visible callouts.
// No device I/O. The entire reference set travels inside the generated HTML.
const tagAreas=[];
function installInspector(canvas,pause,focusBoard){
 const {cards,groups,draw}=makeCatalogue(),el=id=>document.getElementById(id);
 const sheet=el('sheet'),body=el('paperTrail'),hover=el('hoverPart'),library=el('library');
 const viewer=el('viewer'),viewport=el('viewport'),img=el('drawing');
 const ray=new T.Raycaster(),point=new T.Vector2();
 let history=[],current=null,returnTo=null;
 const add=(parent,tag,content='',cls='')=>{
  const element=document.createElement(tag);
  if(cls)element.className=cls;
  element.textContent=content;parent.appendChild(element);return element;
 };
 const button=(parent,label,act,cls='')=>{
  const b=add(parent,'button',label,cls);b.onclick=act;return b;
 };
 function hit(x,y){
  const r=canvas.getBoundingClientRect(),u=(x-r.left)/r.width,v=(y-r.top)/r.height;
  for(const t of tagAreas)if(t.key&&Math.abs(t.x-W*u)<=t.w/2+3&&Math.abs(t.y-Hpx*v)<=t.h/2+3)return t.key;
  point.set(u*2-1,1-v*2);ray.setFromCamera(point,camera);
  const targets=[];
  scene.traverseVisible(o=>{if(o.isMesh&&(o.userData.owners||partOf(o)))targets.push(o)});
  for(const h of ray.intersectObjects(targets,false)){
   const key=h.object.userData.owners?.[h.instanceId]||partOf(h.object);
   if(cards.has(key))return key;
  }
  return null;
 }
 const nav=(parent,key)=>button(parent,cards.get(key).title,()=>open(key));
 function index(){
  add(body,'h2','Схемы и детали');
  add(body,'p','Нажмите на деталь в сцене или выберите её здесь.');
  const search=add(body,'input');search.type='search';search.id='query';
  search.placeholder='Узел, номер агента, канал…';search.setAttribute('aria-label','Найти узел');
  const results=add(body,'div');
  function list(){
   results.replaceChildren();
   const q=search.value.toLowerCase().trim();
   for(const [section,keys] of groups){
    const matches=keys.filter(k=>{
     const item=cards.get(k);
     return (item.title+' '+item.summary+' '+item.fields.flat().join(' ')).toLowerCase().includes(q);
    });
    if(!matches.length)continue;
    add(results,'h3',section);
    const row=add(results,'div','','choices');
    for(const key of matches)nav(row,key);
   }
   if(!results.childElementCount)add(results,'p','Ничего не найдено. Попробуйте название платы или номер.');
  }
  search.oninput=list;list();
 }
 function detail(card){
  add(body,'small',card.section);add(body,'h2',card.title);add(body,'p',card.summary);
  const choices=add(body,'div','','choices'),fig=add(body,'div');
  function figure(id){
   fig.replaceChildren();
   for(const b of choices.children){b.classList.toggle('on',b.dataset.pic===id);b.setAttribute('aria-pressed',String(b.dataset.pic===id))}
   const src=draw.get(id);
   if(typeof src.image==='function')src.image=src.image();
   if(src.notice)add(fig,'p',src.notice,'note');
   const thumb=button(fig,'',()=>expand(src),'thumb');
   thumb.setAttribute('aria-label','Увеличить · '+src.name);
   const image=add(thumb,'img');image.alt=src.name;image.src=src.image;
   const info=add(fig,'div','','source figSource');
   add(info,'span',src.source);button(info,'⤢ Увеличить',()=>expand(src));
  }
  if(card.figures.length>1){
   for(const id of card.figures)button(choices,draw.get(id).name,()=>figure(id)).dataset.pic=id;
  }else add(choices,'strong',draw.get(card.figures[0]).name);
  figure(card.figures[0]);
  add(body,'h3','Параметры');
  const dl=add(body,'dl');
  for(const [name,value] of card.fields){add(dl,'dt',name);add(dl,'dd',value)}
  if(card.items.length){
   const details=add(body,'details');add(details,'summary','Из спецификации проекта');
   const list=add(details,'ul');
   for(const item of card.items)add(list,'li',specs[item]);
   add(details,'p','spec.md · перечень компонентов проекта','source');
  }
  add(body,'h3','Связанные узлы');
  const links=add(body,'div','','choices');
  for(const k of card.related)if(card.key!==k)nav(links,k);
 }
 function open(key,x=null,back=false){
  if(sheet.hidden){
   history=[];returnTo=document.activeElement;pause();
   sheet.classList.toggle('start',x!==null&&x>innerWidth*.57);
  }else if(!back&&key!==current)history.push(current);
  if(x!==null)sheet.classList.toggle('start',x>innerWidth*.57);
  current=key;sheet.hidden=false;sheet.dataset.part=key||'index';
  library.setAttribute('aria-expanded','true');
  el('backPart').hidden=history.length===0;
  el('contents').disabled=!key;
  el('jumpPart').hidden=!/^(sensor|agent)\d+$/.test(key||'');
  body.replaceChildren();
  if(key)detail(cards.get(key));else index();
  body.scrollTop=0;el('dismiss').focus({preventScroll:true});
 }
 function close(){
  if(sheet.hidden)return;
  sheet.hidden=true;library.setAttribute('aria-expanded','false');current=null;
  returnTo?.focus({preventScroll:true});
 }
 el('jumpPart').onclick=()=>{
  const key=current;close();focusBoard(key);
 };
 library.onclick=()=>sheet.hidden?open(null):close();
 el('dismiss').onclick=close;
 el('contents').onclick=()=>open(null);
 el('backPart').onclick=()=>{if(history.length)open(history.pop(),null,true)};
 // A modal drawing, sized independently of the thumbnail. Keep the zoom focal point still.
 let scale=1,fitted=1,ox=0,oy=0;
 function layout(value,x=viewport.clientWidth/2,y=viewport.clientHeight/2){
  if(!img.naturalWidth)return;
  const w=viewport.clientWidth,h=viewport.clientHeight;
  const relX=(viewport.scrollLeft+x-ox)/scale,relY=(viewport.scrollTop+y-oy)/scale;
  fitted=Math.min(w/img.naturalWidth,h/img.naturalHeight);
  scale=fitted*Math.max(1,Math.min(value,12));
  const iw=img.naturalWidth*scale,ih=img.naturalHeight*scale;
  ox=Math.max(0,(w-iw)/2);oy=Math.max(0,(h-ih)/2);
  Object.assign(img.style,{width:iw+'px',height:ih+'px',marginLeft:ox+'px',marginTop:oy+'px'});
  viewport.scrollLeft=relX*scale+ox-x;viewport.scrollTop=relY*scale+oy-y;
  el('fitPage').textContent=Math.round(100*scale/fitted)+'%';
 }
 function expand(pic){
  el('figtitle').textContent=pic.name;
  el('figfoot').textContent=pic.notice||'Колёсико меняет масштаб. Перетаскивайте схему для просмотра деталей.';
  img.alt=pic.name;img.onload=()=>layout(1);
  viewer.showModal();img.src=pic.image;if(img.complete)layout(1);
 }
 el('grow').onclick=()=>layout(scale/fitted*1.5);el('shrink').onclick=()=>layout(scale/fitted/1.5);
 el('fitPage').onclick=()=>layout(1);el('closeFig').onclick=()=>viewer.close();
 viewport.addEventListener('wheel',e=>{
  e.preventDefault();
  const rect=viewport.getBoundingClientRect();
  layout(scale/fitted*Math.exp(-e.deltaY*.002),e.clientX-rect.left,e.clientY-rect.top);
 },{passive:false});
 const fingers=new Map(),dist=(a,b)=>Math.hypot(a.x-b.x,a.y-b.y);
 viewport.onpointerdown=e=>{
  viewport.setPointerCapture(e.pointerId);fingers.set(e.pointerId,{x:e.clientX,y:e.clientY});
 };
 viewport.onpointermove=e=>{
  const prev=fingers.get(e.pointerId);if(!prev)return;
  const here={x:e.clientX,y:e.clientY};
  if(fingers.size===2){
   const other=[...fingers.values()].find(p=>p!==prev),r=viewport.getBoundingClientRect();
   layout(scale/fitted*dist(here,other)/Math.max(1,dist(prev,other)),(here.x+other.x)/2-r.left,(here.y+other.y)/2-r.top);
  }else{
   viewport.scrollLeft+=prev.x-here.x;viewport.scrollTop+=prev.y-here.y;
  }
  fingers.set(e.pointerId,here);
 };
 viewport.onlostpointercapture=e=>fingers.delete(e.pointerId);
 viewer.onclose=()=>fingers.clear();
 window.addEventListener('resize',()=>{if(viewer.open)layout(1)});
 window.addEventListener('keydown',e=>{
  if(viewer.open){
   if(e.key==='+'||e.key==='=')el('grow').click();
   if(e.key==='-')el('shrink').click();
   e.stopImmediatePropagation();return;
  }
  if(sheet.hidden)return;
  if(e.key==='Escape'){e.preventDefault();close()}
  e.stopImmediatePropagation();
 },true);
 // Distinguish a tap from a drag, even if a drag ends at its starting point.
 let candidate=null,raf=0,hoverPoint=null;
 function hideHover(){
  hoverPoint=null;hover.hidden=true;canvas.style.cursor='';
 }
 canvas.addEventListener('pointerdown',e=>{
  hideHover();
  candidate=e.isPrimary&&e.button===0&&!e.shiftKey?{id:e.pointerId,x:e.clientX,y:e.clientY}:null;
 });
 canvas.addEventListener('pointermove',e=>{
  if(candidate&&Math.hypot(candidate.x-e.clientX,candidate.y-e.clientY)>5)candidate=null;
  if(e.buttons||e.pointerType!=='mouse'||viewer.open)return;
  hoverPoint={x:e.clientX,y:e.clientY};
  if(!raf)raf=requestAnimationFrame(()=>{
   raf=0;if(!hoverPoint)return;
   const {x,y}=hoverPoint,card=cards.get(hit(x,y));
   if(!card){hideHover();return}
   canvas.style.cursor='pointer';hover.textContent=card.title;hover.hidden=false;
   hover.style.left=Math.max(4,Math.min(innerWidth-hover.offsetWidth-8,x+14))+'px';
   hover.style.top=Math.max(4,Math.min(innerHeight-hover.offsetHeight-8,y+17))+'px';
  });
 });
 canvas.addEventListener('pointercancel',()=>{candidate=null;hideHover()});
 canvas.addEventListener('pointerleave',hideHover);
 canvas.addEventListener('wheel',hideHover);
 canvas.addEventListener('pointerup',e=>{
  const from=candidate;candidate=null;
  if(!from||e.pointerId!==from.id||Math.hypot(from.x-e.clientX,from.y-e.clientY)>5)return;
  const key=hit(e.clientX,e.clientY);
  if(key)open(key,e.clientX);else close();
 });
 canvas.addEventListener('dblclick',e=>{
  if(hit(e.clientX,e.clientY))e.stopImmediatePropagation();
 },true);
 return {close,hideHover};
}
