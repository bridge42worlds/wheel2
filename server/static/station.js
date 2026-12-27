'use strict';
const $=id=>document.getElementById(id);
const fmt=(v,d=0)=>Number.isFinite(v)?v.toLocaleString('ru-RU',{minimumFractionDigits:d,maximumFractionDigits:d}):'—';
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const text=(id,v)=>$(id).textContent=v;
function tag(id,label,style='') { text(id,label); $(id).className='tag '+style; }
const api=async (path,body)=>{
  const r=await fetch('/api/'+path,{method:body?'POST':'GET',cache:'no-store',
    headers:body?{'Content-Type':'application/json'}:{},body:body?JSON.stringify(body):null,
    signal:AbortSignal.timeout(body?12000:4500)});
  const d=await r.json();
  if(!r.ok||d.ok===false) throw Error(d.error||'Нет ответа от сервера');
  return d;
};
let state=null, connected=false, updating=false, historyG=[], lastStop=0, lastUpdate=0;
const details=$('sheet');
function notice(message,bad=false) {
  $('notice').hidden=false; $('notice').className=bad?'bad':'good';
  $('notice').innerHTML=`<button aria-label="Скрыть сообщение">×</button>${esc(message)}`;
  $('notice').querySelector('button').onclick=()=>$('notice').hidden=true;
}
function warn(...items) {
  text('warning',items.filter(Boolean).join(' · ')); $('warning').hidden=!$('warning').textContent;
}
function modal(title,body,kind=''){
  text('title',title); $('error').hidden=true; $('body').innerHTML=body;
  details.className=kind==='map'?'wide':'';
  if(!details.open)details.showModal();
  details.scrollTop=0;
}
function error(e){if(details.open){text('error',e.message); $('error').hidden=false;}else notice(e.message,true);}
$('close').onclick=$('done').onclick=()=>details.close();
function pt(angle,r){
  const a=angle*Math.PI/180;
  return [180+Math.sin(a)*r,180-Math.cos(a)*r].map(x=>x.toFixed(2)).join(' ');
}
function arc(a,b,r,R,color){
  return `<path d="M${pt(a,R)} A${R} ${R} 0 0 1 ${pt(b,R)} L${pt(b,r)} A${r} ${r} 0 0 0 ${pt(a,r)} Z" fill="${color}"/>`;
}
function label(angle,r,value,size){
  const [x,y]=pt(angle,r).split(' ');
  return `<text x="${x}" y="${y}" font-size="${size}">${value}</text>`;
}
function quality(a,p){
  if(!a.live)return 'Нет связи';
  if(a.bw?.fault)return 'Ошибка платы';
  if(a.bc)return a.bc.mask!==15?'Неполная ячейка':a.bc.n?'Данные XYZ':'Ожидание';
  if(!a.bw?.armed)return 'Ожидание';
  return a.bw.ok?.[p.channel-1]?'Окно принято':'Нет окна';
}
function direction(agents){
  if(agents.length!==6||!agents.every(a=>a.bw?.rev && a.bw.rev===agents[0].bw.rev))return '';
  for(const reverse of [false,true]){
    if(agents.every(a=>{
      const order=a.places.map(p=>p.channel);
      return (reverse?order.reverse():order).join('')===String(a.bw.map);
    }))return reverse?'К питанию · 24 → 1':'От питания · 1 → 24';
  }
  return '';
}
function wheel(id,agents,m,first){
  let html=`<svg viewBox="0 0 360 360" role="group" aria-label="${first?'Места от ввода питания':'Резерв второго колеса'}">`;
  if(first && agents.length){
    agents.forEach((a,i)=>{
      const start=i*60, fault=a.bw?.fault||a.bc&&a.bc.mask!==15;
      const bg=fault?'#ae4334':a.live?'#0d524d':'#203b50';
      html+=`<g class="cell" data-id="${a.agent}" tabindex="0" role="button" aria-label="Агент №${a.agent}, открыть каналы">`;
      html+=arc(start+.8,start+59.2,93,133,bg);
      html+=label(start+30,113,'№'+a.agent,14);
      a.places.forEach(p=>{
        const deg=(p.place-1)*15;
        const bad=a.bw?.armed && a.bw.ok && !a.bw.ok[p.channel-1] || a.bc && !(a.bc.mask & (1<<(p.channel-1)));
        const color=bad?'#bf522e':p.name[0]==='A'?'#047670':'#7157ae';
        html+=`<g><title>Место ${p.place} · №${a.agent} · ${p.name} · ${quality(a,p)}</title>${arc(deg+.5,deg+14.5,136,165,color)}${label(deg+7.5,150,p.place,14)}</g>`;
      });
      if(a.live)html+=`<circle cx="${pt(start+30,86).split(' ')[0]}" cy="${pt(start+30,86).split(' ')[1]}" r="3.8" fill="#1a9579"/>`;
      html+='</g>';
    });
    html+='<path d="M173 3h14l-7 12z" fill="#ce6d23"><title>Ввод питания</title></path>';
  }else{
    for(let i=0;i<24;i++)html+=arc(i*15+.7,i*15+14.3,136,165,i%2?'#e5e7ef':'#e1ebeb');
    for(let i=0;i<6;i++)html+=arc(i*60+1,i*60+59,93,133,'#d1dce2');
    html+='<circle cx="180" cy="180" r="83" fill="none" stroke="#cad8de" stroke-dasharray="3 5"/>';
  }
  const dir=first?direction(agents):'';
  const periods=agents.filter(a=>!a.fw.startsWith('bmi-sim')&&a.bw?.rev&&a.bw.armed>0&&a.bw.armed<(a.bw.target??240)&&a.bw.period>0&&!a.bw.fault)
      .map(a=>a.bw.period).sort((a,b)=>a-b);
  const usePeriod=!Number.isFinite(m?.meas)&&dir&&periods.length>=3;
  const speed=usePeriod?60e6/periods[Math.floor(periods.length/2)]:m?.meas;
  html+=`<text x="180" y="163" class="speed">${fmt(speed,1)}</text>
    <text x="180" y="197" class="hint">об/мин${usePeriod?' · по окнам':''}</text>
    <text x="180" y="228" class="hint">${dir||(!first?'Без карты':agents.some(a=>a.live)?'Ждём профиль':'Нет связи')}</text></svg>`;
  const active=$(id).contains(document.activeElement)?document.activeElement.dataset.id:null;
  if($(id)._svg===html)return;
  $(id)._svg=html; $(id).innerHTML=html;
  if(active)$(id).querySelector('[data-id="'+active+'"]')?.focus({preventScroll:true});
}
function inspect(id){
  const a=state?.agents.find(a=>a.agent===id);
  if(!a)return;
  const pin=[22,23].includes(id)?'D4 / D1':'D4 / D5';
  const info=a.places.map(p=>`<tr><td>${p.place}</td><td>${p.name}</td><td>${quality(a,p)}</td><td>${fmt(a.bw?.counts?.[p.channel-1])}</td></tr>`).join('');
  modal('Агент №'+id,`<p class="note">Шина A · ${pin} &nbsp; Шина B · D8 / D9</p><table><thead><tr><th>Место</th><th>Канал</th><th>Состояние</th><th>Простых</th></tr></thead><tbody>${info}</tbody></table>
    <p class="note">${a.live?esc(a.fw)+' · '+fmt(a.temp,1)+' °C':'Последних данных нет'} · Снимок на момент открытия</p>
    <a href="/bmi-cal" target="_blank">Открыть диагностику ↗</a>`);
}
$('first').onclick=e=>{const g=e.target.closest('.cell');if(g)inspect(+g.dataset.id);};
$('first').onkeydown=e=>{if(e.target.dataset.id && ['Enter',' '].includes(e.key)){e.preventDefault();inspect(+e.target.dataset.id);}};
$('diagram').onclick=()=>modal('Первое колесо · от ввода питания',
  '<a href="/docs/img/wheel1_map.svg" target="_blank"><img alt="Распайка и направления прохода" src="/docs/img/wheel1_map.svg"></a><p class="note">Знак + означает SA0 на 3,3 В, − означает SA0 на земле. Шаг 15° показан условно. Карта второго колеса пока не снята.</p><a href="/docs/bmi_windows.html" target="docs">Инструкция по монтажу ↗</a>','map');
function drive(i,m,c){
  const mode=m?.eff||m?.mode;
  const word=!state?.motors.agents.some(a=>a.alive)?'—':{off:'выкл',pwm:'ШИМ '+fmt(m?.duty)+' ‰',rpm:fmt(m?.rpm,1)+' об/мин',zerog:'по радиусу'}[mode]||'—';
  const field=!coilReady(i)?'—':c?.state==='off'?'выкл':c?esc(c.state)+' '+fmt(c.level/10)+' %':'—';
  $('drive'+i).innerHTML=`<span>Мотор <b>${word}</b></span><span>Поле <b>${field}</b></span>`;
  $('drive'+i).title='Задания контроллера. Прочерк означает отсутствие связи. Обороты показаны отдельно.';
}
function run(s){
  const as=s?.agents||[], packets=as.map(a=>a.bw).filter(p=>p?.rev);
  const same=packets.length===6&&packets.every(p=>p.rev===packets[0].rev);
  const ex=s?.exchange;
  const fault=as.some(a=>a.bw?.fault);
  const live=as.filter(a=>a.live).length;
  const mode=as.some(a=>a.live&&a.fw.startsWith('bmi-sim'))?'Стенд':'Серия';
  const movement=packets.some(p=>p.armed<(p.target??240)&&!p.fault);
  const shown=!connected?'Нет связи':fault?'Ошибка':s.calibration?'Калибровка':s.recording?'Запись фона':movement?mode+' · сбор':
    packets.length? (same?'Сбор окон окончен':'Частичные данные'):'Ожидание';
  tag('phase',shown,fault?'bad':movement||s?.calibration?'good':'');
  tag('online',live+' / 6 на связи',live===6?'good':live?'warn':'');
  const ready=as.reduce((n,a)=>n+a.places.filter(p=>['Данные XYZ','Окно принято'].includes(quality(a,p))).length,0);
  const values=[['Датчики',ready+' / 24'],['Обороты',fmt(ex?.turns)],['Простых в таблице',fmt(ex?.total)],['Обмен 6 из 6',ex?.heard==null?'—':fmt(ex.heard)+' / '+fmt(ex.sample)]];
  $('metrics').innerHTML=values.map(([k,v])=>`<div><small>${k}</small><strong>${v}</strong></div>`).join('');
  let note=direction(as)||'18° · ±8 g · модуль и соседи';
  if(ex?.turns>256)note+=' · последние '+ex.sample+' оборотов';
  if(!same&&packets.length)note='Нет единой ревизии шести плат';
  if(mode==='Стенд')note='Эмуляция · '+note;
  text('runInfo',note);
}
function trend(primary,now){
  if(!primary.live)historyG=[];
  if(primary.live&&primary.time&&primary.g!=null&&historyG.at(-1)?.time!==primary.time)
    historyG.push({time:primary.time,v:primary.g});
  historyG=historyG.filter(h=>h.time>now-120);
  if(historyG.length<2){$('trend').innerHTML=`<span>${primary.live?'Копится история':'Нет свежих данных'}</span>`;return;}
  const min=Math.min(...historyG.map(h=>h.v)), max=Math.max(...historyG.map(h=>h.v)), span=Math.max(max-min,.00001);
  let path='';
  historyG.forEach(({time,v},i)=>{
    const x=320*(time-now+120)/120, y=50-75*(v-(max+min)/2)/span;
    path+=(i&&time-historyG[i-1].time<16?'L':'M')+x+' '+y;
  });
  $('trend').innerHTML=`<svg viewBox="0 0 320 100" preserveAspectRatio="none"><title>Вертикальная компонента за 2 мин · ${fmt(min,6)}…${fmt(max,6)} g</title><path d="${path}" fill="none" stroke="#00746e" stroke-width="2"/></svg>`;
}
function point(channel,name,g,info=''){
  return `<div class="point" title="${esc(info)}"><em class="${channel.startsWith('№')?'single':channel[0]==='B'?'busB':''}">${esc(channel)}</em><span>${esc(name)}</span><strong class="${g==null?'muted':''}">${g==null?'—':fmt(g,5)+' g'}</strong></div>`;
}
function witnesses(s){
  const p=s?.primary||{};
  tag('mainStatus',p.live?'На связи':'Нет связи',p.live?'good':'');
  text('g',fmt(p.g,6)); text('delta',p.delta==null?'Δ —':'Δ '+fmt(p.delta,1)+' мкg');
  trend(p,s?.timestamp);
  text('mainText',p.live?p.text:'ADXL355 · главный датчик');
  let html='';
  for(const cell of s?.cells||[]){
    const bmi=cell.kind==='bmi';
    const label=bmi?'BMI160 · |a|':'Статика · вертикаль';
    html+=`<div class="group">${label} · ${cell.agent?'№'+cell.agent:'плата не назначена'}${cell.agent&&!cell.data?' · нет данных':''}${bmi&&cell.data&&cell.data.mask!==15?' · проверьте шину':''}</div>`;
    cell.names.forEach((name,i)=>{
      html+=point(bmi?['A68','B68','A69','B69'][i]:'№'+(cell.agent||'—'),name,bmi?cell.data?.g[i]:cell.data?.g,
        bmi?'Среднее модуля по последнему пакету BMI160':'Вертикальная компонента');
    });
  }
  if(s?.others.length)html+='<div class="group">Другие датчики · вертикаль</div>';
  for(const a of s?.others||[])html+=point('№'+a.agent,a.agent===9?'Телефон':'Статический датчик',a.g,a.text);
  $('points').innerHTML=html;
}
function render(s){
  const as=s?.agents||[],w=s?.motors.wheels||{},coils=s?.coils.wheels||{};
  wheel('first',as,w.a,true);wheel('second',[],w.b,false);
  drive(1,w.a,coils[1]);drive(2,w.b,coils[2]);
  run(s);witnesses(s);
  text('safety',!s?'Защита · нет данных':s.safety.on?'Защита включена':'Защита выключена');
  const temps=as.map(a=>a.temp).filter(Number.isFinite);
  text('heat',temps.length?'Макс. температура плат '+fmt(Math.max(...temps),1)+' °C':'');
  if(s){
    const alarm=s.safety.latched?.length?s.safety.alarms.at(-1)?.text||'Сработала защита':'';
    warn(alarm,!s.safety.on&&'Защита выключена',s.static_error,s.program&&'Активна программа или сессия',
      ['dev','maybe','dist','inst'].includes(s.primary.status)&&'Проверьте статику №8',
      as.some(a=>a.bw?.fault)&&'Ошибка сбора на колесе 1');
  }
}
async function refresh(){
  if(updating)return;
  updating=true;
  try{
    const data=await api('station');
    state=data; connected=true; lastUpdate=Date.now();
    render(data); tag('connection','Сервер','good');
    text('clock',new Date(data.timestamp*1000).toLocaleTimeString('ru-RU'));
  }catch(e){
    connected=false; state=null; render(null);
    tag('connection','Офлайн','bad'); text('clock','—');
    warn('Сервер недоступен. Показания и состояние установки неизвестны.');
  }finally{updating=false;}
}
function available(){
  if(connected&&state&&Date.now()-lastUpdate<6000)return true;
  notice('Нет свежего ответа сервера. Проверьте соединение.',true);return false;
}
function requireIdle(){
  if(!state||!connected||Date.now()-lastUpdate>6000)throw Error('Обновите связь с сервером');
  if(!state.safety.on||state.safety.latched?.length)throw Error('Проверьте состояние защиты');
  if(state.recording||state.program)throw Error('Завершите запись эталона или текущую программу');
}
async function command(button,url,payload,message){
  const stamp=lastStop;
  button.disabled=true;
  try{
    const result=await api(url,payload);
    if(stamp!==lastStop)return;
    details.close();
    notice(typeof message==='function'?message(result):message);
    await refresh();
  }catch(e){error(e);}finally{button.disabled=false;}
}
async function halt(){
  lastStop++;
  if(details.open)details.close();
  notice('Отправляю команды остановки…');
  try{
    const r=await api('station',{action:'stop'});
    const missing=r.offline.length?'Вне сети №'+r.offline.join(', №'):'';
    const failed=r.failed.join(' · ');
    notice(['Запрошена остановка моторов, поля и сбора. Проверьте остановку на установке.',missing,failed].filter(Boolean).join(' '),!!(missing||failed));
    await refresh();
  }catch(e){notice('Остановка не подтверждена. Проверьте установку на месте. '+e.message,true);}
}
$('stop').onclick=$('stopInside').onclick=halt;
function motorReady(){
  return state?.motors?.agents?.some(a=>a.alive)&&state.motors.pair==='free'&&!state.motors.phase_on&&!state.motors.mod;
}
function coilReady(i){return state?.coils?.agents?.[i]?.alive;}
$('manual').onclick=()=>{
  if(!available())return;
  modal('Ручное управление',`<form id="motorForm">
    <label>Колесо<select id="which"><option value="1">1 · BMI160</option><option value="2">2 · в сборке</option></select></label>
    <h3>Вращение</h3>
    <div class="line"><label>Режим<select id="mode"><option value="pwm">ШИМ, ‰</option><option value="rpm">Об/мин</option><option value="zerog">По радиусу</option></select></label>
    <label id="setBox">Задание<input type="number" id="setpoint" required></label>
    <label>Направление<select id="rotation"><option value="1">Прямое</option><option value="-1">Обратное</option></select></label></div>
    <div class="line"><button class="primary" id="applyMotor">Применить</button><button type="button" id="offMotor">Стоп моторов</button></div>
    <small id="motorNote"></small></form><hr>
    <form id="coilForm"><h3>Постоянное поле</h3><div class="line">
    <label>Полярность<select id="polarity"><option value="+">Прямая (+)</option><option value="-">Обратная (−)</option></select></label>
    <label>Уровень, %<input type="number" required min="5" max="100" id="level"></label></div>
    <div class="line"><button class="primary" id="applyCoil">Подать поле</button><button type="button" id="offCoil">Выключить поле</button></div>
    <small id="coilNote"></small></form><hr>
    <div class="line"><a href="/bmi-cal" target="_blank">Калибровка ↗</a><a href="/acc" target="_blank">Эталон статики ↗</a><a href="/archive" target="_blank">Сервисный пульт ↗</a></div>`,'manual');
  const wheel=()=>$('which').value==='1'?'a':'b';
  function setMode(){
    const mode=$('mode').value;
    const rpm=mode==='rpm';
    $('setBox').hidden=mode==='zerog';
    $('setBox').style.display=mode==='zerog'?'none':'flex';
    const field=$('setpoint');
    field.disabled=mode==='zerog';
    field.min=rpm?'0.1':'1';field.max=rpm?state.motors.rpm_full:1000;field.step=rpm?'0.1':'1';
    field.value='';field.placeholder=rpm?'об/мин':'1–1000';
  }
  function select(){
    if(!state)return;
    const i=$('which').value;
    const m=state.motors.wheels[wheel()],c=state.coils.wheels[i];
    $('mode').value=m.mode==='off'?'pwm':m.mode;
    $('rotation').value=m.dir;
    $('polarity').value=c.state==='-'?'-':'+';
    $('level').value='';
    $('applyMotor').disabled=!motorReady();$('applyCoil').disabled=!coilReady(i);
    text('motorNote',motorReady()?'Задание применяется только к выбранному колесу.':'Нужны связь с контроллером и независимый режим моторов.');
    text('coilNote',coilReady(i)?'Постоянное поле выбранного колеса.':'Нет связи с контроллером обмотки.');
    setMode();
  }
  $('mode').onchange=setMode;$('which').onchange=select;select();
  $('offMotor').onclick=e=>command(e.currentTarget,'motors',{stop:true},'Запрошена остановка обоих моторов.');
  $('offCoil').onclick=e=>command(e.currentTarget,'coils',{wheel:$('which').value,state:'off'},'Выключение поля запрошено для выбранного колеса.');
  $('motorForm').onsubmit=e=>{
    e.preventDefault();
    try{
      requireIdle();
      const i=$('which').value, mode=$('mode').value,dir=+$('rotation').value;
      if(!motorReady())throw Error('Контроллер недоступен или колёса связаны');
      const m=state.motors.wheels[wheel()];
      if((m.duty||m.mode!=='off')&&m.dir!==dir)throw Error('Сначала остановите мотор и дождитесь полной остановки');
      const target=mode==='zerog'?'по радиусу':$('setpoint').value+(mode==='rpm'?' об/мин':' ‰');
      if(!confirm('Колесо '+i+' · '+target+' · '+(dir===1?'прямое':'обратное')+' направление. Запустить вращение?'))return;
      const body={wheel:wheel(),mode,dir,flip:0,zg:0};
      if(mode!=='zerog')body[mode]=+$('setpoint').value;
      command($('applyMotor'),'motors',body,'Задание мотора отправлено. Проверьте фактическое вращение.');
    }catch(e){error(e);}
  };
  $('coilForm').onsubmit=e=>{
    e.preventDefault();
    try{
      requireIdle();
      const wheel=$('which').value,polarity=$('polarity').value,level=+$('level').value;
      if(!coilReady(wheel))throw Error('Нет связи с контроллером обмотки');
      if(confirm('Подать поле на колесо '+wheel+' · '+polarity+' · '+level+' %?'))
        command($('applyCoil'),'coils',{wheel,state:polarity,level:level*10,ac:null},'Задание поля отправлено. Проверьте ток обмотки.');
    }catch(e){error(e);}
  };
};
const directions={from_supply:'От питания · 1 → 24',to_supply:'К питанию · 24 → 1'};
function checkSeries(){
  requireIdle();
  if(state.calibration)throw Error('Идёт калибровка');
  if(state.agents.some(a=>!a.live||a.fw!=='bmi-air3'||!a.bw))throw Error('Для старта нужны свежие отчёты шести плат bmi-air3');
  if(state.agents.some(a=>a.bw.fault))throw Error('Ошибка на плате. Откройте диагностику.');
  if(state.agents.some(a=>a.bw.rev&&a.bw.armed<(a.bw.target??241)))throw Error('Уже идёт сбор');
}
$('series').onclick=()=>{
  if(!available())return;
  modal('Серия · Колесо 1',`<p class="desc">6 агентов · 24 BMI160 · окно 18° · ±8 g · модуль с соседями</p>
  <form id="seriesForm"><label>Порядок прохода верхней точки<select id="dir" required><option value="">Выберите направление</option>
  <option value="from_supply">От питания · 1 → 24</option><option value="to_supply">К питанию · 24 → 1</option></select></label>
  <label>Профиль калибровки<select id="profile" required></select></label>
  <label>Рабочих оборотов<input id="turns" type="number" value="240" min="1" max="3000" required></label>
  <small>Плюс один подготовительный оборот. Эта команда запускает только сбор и обмен. Вращение и поле управляются отдельно.</small>
  <div class="line"><button class="primary" id="startRun">Начать сбор</button><a href="/bmi-cal" target="_blank">Калибровка и диагностика ↗</a></div>
  <p class="note" id="preflight"></p></form>`,'series');
  function validate(){
    let hint='';
    try{checkSeries();}catch(e){hint=e.message;}
    const files=Object.keys(state?.profiles||{}).filter(n=>directions[state.profiles[n]]);
    if(!files.length)hint='Нет профиля первого колеса. Сначала проведите калибровку.';
    const options=files.filter(n=>state.profiles[n]===$('dir').value);
    $('profile').replaceChildren(...(options.length?options.map(n=>new Option(n,n)):[new Option('Нет подходящего профиля','')]));
    $('startRun').disabled=!options.length||!!hint;
    text('preflight',hint);
  }
  $('dir').onchange=validate;validate();
  $('seriesForm').onsubmit=e=>{
    e.preventDefault();
    try{
      checkSeries();
      const direction=$('dir').value,profile=$('profile').value,turns=+$('turns').value;
      if(!direction||state.profiles[profile]!==direction)throw Error('Проверьте направление и профиль');
      if(confirm('Колесо 1 · '+directions[direction]+' · '+turns+' оборотов. Начать сбор?'))
        command($('startRun'),'bmi-cal',{action:'apply',direction,profile,turns},r=>'Команда отправлена на '+r.sent.length+' плат. Проверьте приём на экране калибровки.');
    }catch(e){error(e);}
  };
};
$('positions').onclick=()=>{
  if(!available())return;
  modal('Точки статики',`<p class="desc">Центр закреплён за №8. Укажите номер неподвижного агента и положение каждого датчика относительно центра. Для будущей ячейки оставьте номер пустым.</p>
    <form id="locationForm"><div id="groups"></div>
    <div class="line"><button type="button" id="addBmi">+ 4 BMI160</button><button type="button" id="addSingle">+ Датчик S</button></div>
    <small>BMI160 · поток bmi-cal2, средний модуль по пакету. Датчик S · вертикальная компонента. Изменения касаются только отображения.</small>
    <button class="primary" id="savePoints">Сохранить точки</button></form>`,'positions');
  function add(kind,agent,names){
    const group=document.createElement('fieldset');group.dataset.kind=kind;
    const bmi=kind==='bmi';
    group.innerHTML=`<div class="line"><b>${bmi?'Ячейка BMI160':'Один датчик S'}</b><button type="button" class="link">Убрать</button></div>
      <label>Агент №<input class="agent" type="number" min="1" max="65535" placeholder="Не назначен" value="${agent??''}"></label>
      <div class="cols">${names.map((n,i)=>`<label>${bmi?['A68','B68','A69','B69'][i]:'Место'}<input class="name" required maxlength="48" value="${esc(n)}"></label>`).join('')}</div>`;
    group.querySelector('button').onclick=()=>group.remove();
    $('groups').append(group);
  }
  state.cells.forEach(c=>add(c.kind,c.agent,c.names));
  $('addBmi').onclick=()=>add('bmi',null,['Сверху','Справа','Снизу','Слева']);
  $('addSingle').onclick=()=>add('single',null,['Рядом с установкой']);
  $('locationForm').onsubmit=e=>{
    e.preventDefault();
    const groups=[...$('groups').children].map(g=>({kind:g.dataset.kind,agent:+g.querySelector('.agent').value||null,
      names:[...g.querySelectorAll('.name')].map(n=>n.value)}));
    command($('savePoints'),'station',{action:'positions',groups},'Расположение датчиков сохранено.');
  };
};
refresh();
setInterval(refresh,1800);
