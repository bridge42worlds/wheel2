'use strict';

// The sensor is rigidly attached to the rim. Opposite readings cancel the
// fixed sensor offset in the in-plane components. No compass or motor sign.
function rimFieldPlane(points){
  if(points.length!==4||points.some(p=>p.length!==3||!p.every(Number.isFinite)))return null;
  const [a,b,c,d]=points;
  const u=a.map((x,i)=>(x-c[i])/2),v=b.map((x,i)=>(x-d[i])/2);
  const center=a.map((x,i)=>(x+b[i]+c[i]+d[i])/4);
  const radius=Math.hypot(...u), other=Math.hypot(...v);
  const drift=Math.hypot(...a.map((x,i)=>(x+c[i]-b[i]-d[i])/2));
  const cross=u.map((x,i)=>u[(i+1)%3]*v[(i+2)%3]-u[(i+2)%3]*v[(i+1)%3]);
  const area=Math.hypot(...cross);
  // Reject a collapsed or badly distorted four-point circle. Guide only.
  if(Math.min(radius,other)<1||Math.min(radius,other)<.75*Math.max(radius,other)||
     drift>.25*Math.max(radius,other)||area<.93*radius*other)return null;
  return {center,axis:cross.map(x=>x/area)};
}

function rimFieldAmplitude(sample,plane){
  const v=sample.map((x,i)=>x-plane.center[i]);
  const axial=v.reduce((s,x,i)=>s+x*plane.axis[i],0);
  return Math.hypot(...v.map((x,i)=>x-axial*plane.axis[i]));
}

const fieldGuides=new Map();
function openFieldGuide(wheel,agent){
  const key=wheel+'/'+agent;
  if(!fieldGuides.has(key))fieldGuides.set(key,{mode:'four',points:[],time:0,reference:null});
  const guide=fieldGuides.get(key);
  modal('Ориентация · К'+wheel+' · №'+agent,`
    <div id="rimGuide">
      <label>Ось датчика вдоль вала колеса<select id="guideAxis">
        <option value="four">Не знаю · по четырём положениям</option>
        <option value="0">X · приближённо</option>
        <option value="1">Y · приближённо</option>
        <option value="2">Z · приближённо</option>
      </select></label>
      <div class="reading" aria-live="polite">Поле в плоскости колеса
        <strong id="guideValue"></strong><div id="guideDelta"></div>
        <small id="guideAxes"></small><small id="guideStatus"></small>
      </div>
      <div id="guideHelp"></div>
      <div class="guideControls">
        <button class="primary" id="guideTake"></button>
        <button id="guideReset">Сбросить</button>
      </div>
      <small>Только показания. Обновление примерно раз в 5 с. Двигатель и обе катушки должны быть выключены.
      Влияют металл, проводка и местные источники поля. После перемонтажа повторите настройку.</small>
    </div>`);
  const panel=$('rimGuide'), select=$('guideAxis'), take=$('guideTake');
  select.value=guide.mode;
  const positions=['сверху','справа','снизу','слева'];
  function reset(){
    Object.assign(guide,{mode:select.value,points:[],time:0,reference:null});
    panel.refresh();
  }
  function reading(){
    const m=(wheel===1?state?.agents:state?.agents2)?.find(a=>a.agent===agent)?.magnetometer;
    if(!connected||Date.now()-lastUpdate>=6000||!m?.fresh||
       m.age+(Date.now()-lastUpdate)/1000>=15)return {error:'Нет свежего отсчёта'};
    if(m.clipped)return {error:'Насыщение датчика'};
    if(state.threshold?.active||state.program||
       Object.values(state.motors.wheels).some(s=>s.mode!=='off'||s.duty)||
       Object.values(state.coils.wheels).some(s=>s.state!=='off'))return {error:'Для ориентации нужен покой без поля катушек'};
    return {m};
  }
  function plane(){
    if(guide.mode==='four')return rimFieldPlane(guide.points);
    return {center:[0,0,0],axis:[0,1,2].map(i=>Number(i===+guide.mode))};
  }
  panel.refresh=()=>{
    const {m,error}=reading(), p=plane(), n=guide.points.length;
    const value=m&&p?rimFieldAmplitude(m.ut,p):null;
    const delta=value!==null&&guide.reference!==null?value-guide.reference:null;
    text('guideValue',value===null?'—':fmt(value,1)+' мкТл');
    text('guideDelta',delta===null?'':'От отметки '+fmt(guide.reference,1)+' мкТл · '+(delta>0?'+':'')+fmt(delta,1)+' мкТл');
    text('guideAxes',m?m.ut.map((x,i)=>'XYZ'[i]+' '+fmt(x,1)).join(' · ')+' мкТл':'');
    text('guideStatus',error||(m.t<=guide.time?'Ждём следующий отсчёт':'Отсчёт '+fmt(m.age,1)+' с назад'));
    if(p){
      text('guideHelp','Теперь поворачивайте всю стойку по горизонтали. После каждого поворота дождитесь свежих данных. Ищите наименьшее устойчивое значение.'+
        (guide.mode==='four'?'':' В этом режиме смещение датчика не учтено.'));
      take.textContent=guide.reference===null?'Запомнить для сравнения':'Обновить отметку';
    }else if(n===4){
      text('guideHelp','Четыре замера не дали устойчивой оценки. Проверьте положения и повторите с неподвижной стойкой.');
      take.textContent='Нет оценки';
    }else{
      text('guideHelp','Стойка неподвижна, привод отсоединён. Поставьте датчик '+positions[n]+
        ' и дождитесь нового отсчёта после остановки колеса. Снимите четыре положения по четверти оборота.');
      take.textContent=(n+1)+'/4 · Записать '+positions[n];
    }
    take.disabled=!m||m.t<=guide.time||(!p&&n===4);
  };
  take.onclick=()=>{
    const {m}=reading(), p=plane();
    if(!m||m.t<=guide.time)return panel.refresh();
    if(p)guide.reference=rimFieldAmplitude(m.ut,p);
    else if(guide.points.length<4)guide.points.push(m.ut.slice());
    guide.time=m.t;
    panel.refresh();
  };
  select.onchange=reset;
  $('guideReset').onclick=reset;
  panel.refresh();
}
